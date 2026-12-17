package dev.sarp.gharchive.writer.impl;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;

import com.clickhouse.client.api.Client;
import com.clickhouse.client.api.command.CommandResponse;
import com.clickhouse.client.api.insert.InsertResponse;
import com.clickhouse.data.ClickHouseFormat;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import dev.sarp.gharchive.config.ClickHouseConfig;
import dev.sarp.gharchive.model.GithubEvent;
import dev.sarp.gharchive.model.ImportFileState;
import dev.sarp.gharchive.writer.DataWriter;
import dev.sarp.gharchive.writer.ImportStateStore;

public final class ClickHouseWriter implements DataWriter, ImportStateStore {
    private static final Pattern SAFE_IDENTIFIER = Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");
    private static final String EVENTS_TABLE = "github_events";
    private static final String IMPORTS_TABLE = "imported_files";
    private static final DateTimeFormatter CLICKHOUSE_DATE_TIME =
            DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss.SSSSSS").withZone(ZoneOffset.UTC);

    private final Client client;
    private final ObjectMapper mapper = new ObjectMapper();
    private final String database;
    private final String qualifiedEventsTable;
    private final String qualifiedImportsTable;
    private final int timeoutSeconds;

    public ClickHouseWriter(ClickHouseConfig config) throws Exception {
        Objects.requireNonNull(config, "config");
        this.database = requireIdentifier(config.database());
        this.qualifiedEventsTable = quote(database) + "." + quote(EVENTS_TABLE);
        this.qualifiedImportsTable = quote(database) + "." + quote(IMPORTS_TABLE);
        this.timeoutSeconds = config.timeoutSeconds();
        this.client = new Client.Builder()
                .addEndpoint(config.endpoint())
                .setUsername(config.username())
                .setPassword(config.password())
                .setConnectTimeout(config.timeoutSeconds(), ChronoUnit.SECONDS)
                .setExecutionTimeout(config.timeoutSeconds(), ChronoUnit.SECONDS)
                .setSocketTimeout(config.timeoutSeconds(), ChronoUnit.SECONDS)
                .compressClientRequest(false)
                .compressServerResponse(false)
                .build();

        try {
            initializeSchema();
        } catch (Exception e) {
            client.close();
            throw e;
        }
    }

    @Override
    public int writeBatch(List<GithubEvent> events) throws Exception {
        if (events.isEmpty()) {
            return 0;
        }

        Instant ingestedAt = Instant.now();
        StringBuilder jsonLines = new StringBuilder(events.size() * 256);
        for (GithubEvent event : events) {
            ObjectNode row = mapper.createObjectNode();
            row.put("event_id", event.eventId());
            row.put("type", event.type());
            row.put("created_at", CLICKHOUSE_DATE_TIME.format(event.createdAt()));
            row.put("repo_id", event.repoId());
            row.put("repo_name", event.repoName());
            row.put("actor_id", event.actorId());
            row.put("actor_login", event.actorLogin());
            row.put("payload_action", event.payloadAction());
            row.put("payload_json", event.payloadJson());
            row.put("source_file", event.sourceFile());
            row.put("ingested_at", CLICKHOUSE_DATE_TIME.format(ingestedAt));
            jsonLines.append(mapper.writeValueAsString(row)).append('\n');
        }

        insertJsonEachRow(qualifiedEventsTable, jsonLines.toString());
        return events.size();
    }

    @Override
    public boolean isCompleted(String sourceFile, String checksum) {
        String sql = """
                SELECT count() AS completed
                FROM %s FINAL
                WHERE source_file = {source_file:String}
                  AND checksum = {checksum:String}
                  AND status = 'COMPLETED'
                """.formatted(qualifiedImportsTable);

        var records = client.queryAll(sql, Map.of(
                "source_file", sourceFile,
                "checksum", checksum));
        return !records.isEmpty() && records.getFirst().getLong("completed") > 0;
    }

    @Override
    public void save(ImportFileState state) throws Exception {
        ObjectNode row = mapper.createObjectNode();
        row.put("source_file", state.sourceFile());
        row.put("checksum", state.checksum());
        row.put("file_size", state.fileSize());
        row.put("status", state.status().name());
        row.put("total_rows", state.totalRows());
        row.put("valid_rows", state.validRows());
        row.put("invalid_rows", state.invalidRows());
        row.put("inserted_rows", state.insertedRows());
        row.put("error_message", state.errorMessage());
        row.put("started_at", CLICKHOUSE_DATE_TIME.format(state.startedAt()));
        row.put("updated_at", CLICKHOUSE_DATE_TIME.format(state.updatedAt()));
        insertJsonEachRow(qualifiedImportsTable, mapper.writeValueAsString(row) + "\n");
    }

    private void insertJsonEachRow(String table, String jsonLines) throws Exception {
        byte[] bytes = jsonLines.getBytes(StandardCharsets.UTF_8);
        try (var input = new ByteArrayInputStream(bytes);
                InsertResponse ignored = client.insert(table, input, ClickHouseFormat.JSONEachRow)
                        .get(timeoutSeconds, TimeUnit.SECONDS)) {
            // Successful future completion confirms that ClickHouse accepted the rows.
        }
    }

    private void initializeSchema() throws Exception {
        execute("CREATE DATABASE IF NOT EXISTS " + quote(database));
        execute("""
                CREATE TABLE IF NOT EXISTS %s
                (
                    event_id String,
                    type LowCardinality(String),
                    created_at DateTime64(3, 'UTC'),
                    repo_id UInt64,
                    repo_name String,
                    actor_id UInt64,
                    actor_login String,
                    payload_action LowCardinality(String),
                    payload_json String,
                    source_file String,
                    ingested_at DateTime64(6, 'UTC')
                )
                ENGINE = ReplacingMergeTree(ingested_at)
                PARTITION BY toYYYYMM(created_at)
                ORDER BY (created_at, event_id)
                """.formatted(qualifiedEventsTable));
        execute("""
                CREATE TABLE IF NOT EXISTS %s
                (
                    source_file String,
                    checksum FixedString(64),
                    file_size UInt64,
                    status LowCardinality(String),
                    total_rows UInt64,
                    valid_rows UInt64,
                    invalid_rows UInt64,
                    inserted_rows UInt64,
                    error_message String,
                    started_at DateTime64(6, 'UTC'),
                    updated_at DateTime64(6, 'UTC')
                )
                ENGINE = ReplacingMergeTree(updated_at)
                ORDER BY (source_file, checksum)
                """.formatted(qualifiedImportsTable));
    }

    private void execute(String sql) throws Exception {
        try (CommandResponse ignored = client.execute(sql).get(timeoutSeconds, TimeUnit.SECONDS)) {
            // Closing the response releases the underlying HTTP connection.
        }
    }

    @Override
    public void close() {
        client.close();
    }

    private static String requireIdentifier(String identifier) {
        if (!SAFE_IDENTIFIER.matcher(identifier).matches()) {
            throw new IllegalArgumentException("Unsafe ClickHouse identifier: " + identifier);
        }
        return identifier;
    }

    private static String quote(String identifier) {
        return "`" + requireIdentifier(identifier) + "`";
    }
}
