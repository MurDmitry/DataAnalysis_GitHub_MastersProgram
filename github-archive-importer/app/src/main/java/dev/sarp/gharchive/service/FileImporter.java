package dev.sarp.gharchive.service;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.zip.GZIPInputStream;

import com.fasterxml.jackson.core.JsonProcessingException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import dev.sarp.gharchive.model.GithubEvent;
import dev.sarp.gharchive.model.ImportFileState;
import dev.sarp.gharchive.model.ImportResult;
import dev.sarp.gharchive.parser.EventParser;
import dev.sarp.gharchive.writer.DataWriter;
import dev.sarp.gharchive.writer.ImportStateStore;

public final class FileImporter {
    private static final Logger log = LoggerFactory.getLogger(FileImporter.class);
    private static final int MAX_LOGGED_INVALID_ROWS = 10;

    private final EventParser parser;
    private final DataWriter writer;
    private final ImportStateStore stateStore;
    private final int batchSize;

    public FileImporter(EventParser parser, DataWriter writer, ImportStateStore stateStore, int batchSize) {
        this.parser = Objects.requireNonNull(parser, "parser");
        this.writer = Objects.requireNonNull(writer, "writer");
        this.stateStore = Objects.requireNonNull(stateStore, "stateStore");
        if (batchSize <= 0) {
            throw new IllegalArgumentException("batchSize must be greater than zero");
        }
        this.batchSize = batchSize;
    }

    public ImportResult importFile(Path inputPath) throws Exception {
        Path file = inputPath.toAbsolutePath().normalize();
        validateInput(file);

        String sourceFile = file.getFileName().toString();
        long fileSize = Files.size(file);
        String checksum = ChecksumUtils.sha256(file);
        if (stateStore.isCompleted(sourceFile, checksum)) {
            return ImportResult.skipped(sourceFile);
        }

        Instant startedAt = Instant.now();
        stateStore.save(ImportFileState.started(sourceFile, checksum, fileSize, startedAt));

        long totalRows = 0;
        long validRows = 0;
        long invalidRows = 0;
        long insertedRows = 0;
        int batchCount = 0;
        List<GithubEvent> batch = new ArrayList<>(batchSize);

        try (var fileStream = Files.newInputStream(file);
                var gzipStream = new GZIPInputStream(fileStream);
                var textStream = new InputStreamReader(gzipStream, StandardCharsets.UTF_8);
                var reader = new BufferedReader(textStream)) {
            String line;
            while ((line = reader.readLine()) != null) {
                totalRows++;
                try {
                    batch.add(parser.parse(line, sourceFile));
                    validRows++;
                } catch (JsonProcessingException | IllegalArgumentException e) {
                    invalidRows++;
                    if (invalidRows <= MAX_LOGGED_INVALID_ROWS) {
                        log.warn("Skipping invalid row {} in {}: {}", totalRows, sourceFile, e.getMessage());
                    }
                    continue;
                }

                if (batch.size() == batchSize) {
                    insertedRows += writer.writeBatch(batch);
                    batchCount++;
                    batch.clear();
                }
            }

            if (!batch.isEmpty()) {
                insertedRows += writer.writeBatch(batch);
                batchCount++;
                batch.clear();
            }

            verifyCounts(totalRows, validRows, invalidRows, insertedRows);
            ImportResult result = new ImportResult(
                    sourceFile, totalRows, validRows, invalidRows, insertedRows,
                    batchCount, false, Duration.between(startedAt, Instant.now()));
            stateStore.save(ImportFileState.completed(
                    sourceFile, checksum, fileSize, result, startedAt, Instant.now()));
            return result;
        } catch (Exception e) {
            try {
                stateStore.save(ImportFileState.failed(
                        sourceFile, checksum, fileSize,
                        totalRows, validRows, invalidRows, insertedRows,
                        conciseMessage(e), startedAt, Instant.now()));
            } catch (Exception stateError) {
                e.addSuppressed(stateError);
            }
            throw e;
        }
    }

    private static void validateInput(Path file) {
        if (!Files.isRegularFile(file)) {
            throw new IllegalArgumentException("Input file does not exist or is not a regular file: " + file);
        }
        if (!file.getFileName().toString().endsWith(".json.gz")) {
            throw new IllegalArgumentException("Input file must end with .json.gz: " + file);
        }
    }

    private static void verifyCounts(long totalRows, long validRows, long invalidRows, long insertedRows) {
        if (totalRows != validRows + invalidRows) {
            throw new IllegalStateException("Count mismatch: total must equal valid + invalid");
        }
        if (insertedRows != validRows) {
            throw new IllegalStateException("Count mismatch: inserted must equal valid");
        }
    }

    private static String conciseMessage(Exception exception) {
        String message = exception.getMessage();
        String text = message == null || message.isBlank()
                ? exception.getClass().getSimpleName()
                : exception.getClass().getSimpleName() + ": " + message;
        return text.length() <= 2_000 ? text : text.substring(0, 2_000);
    }
}
