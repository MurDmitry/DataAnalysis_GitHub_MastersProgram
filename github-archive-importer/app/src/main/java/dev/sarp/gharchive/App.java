package dev.sarp.gharchive;

import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.List;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import dev.sarp.gharchive.config.ClickHouseConfig;
import dev.sarp.gharchive.model.ImportFileState;
import dev.sarp.gharchive.model.ImportResult;
import dev.sarp.gharchive.parser.EventParser;
import dev.sarp.gharchive.service.ChecksumUtils;
import dev.sarp.gharchive.service.FileImporter;
import dev.sarp.gharchive.service.GhArchiveDownloader;
import dev.sarp.gharchive.writer.impl.ClickHouseWriter;

public final class App {
    private static final Logger log = LoggerFactory.getLogger(App.class);
    private static final int DEFAULT_BATCH_SIZE = 5_000;
    private static final String DEFAULT_ARCHIVE_URL = "https://data.gharchive.org/";

    private App() {
    }

    public static void main(String[] args) {
        int exitCode = run(args);
        if (exitCode != 0) {
            System.exit(exitCode);
        }
    }

    static int run(String[] args) {
        if (args.length == 1 && !args[0].startsWith("-")) {
            return runImport(Path.of(args[0]));
        }
        if (args.length == 2 && "import".equals(args[0])) {
            return runImport(Path.of(args[1]));
        }
        if (args.length == 4 && "download-import".equals(args[0])) {
            return runDownloadImport(args[1], args[2], Path.of(args[3]));
        }

        printUsage();
        return 2;
    }

    private static int runImport(Path inputFile) {
        try (ClickHouseWriter writer = new ClickHouseWriter(ClickHouseConfig.fromEnvironment())) {
            FileImporter importer = createImporter(writer);
            importAndLog(importer, inputFile);
            return 0;
        } catch (Exception e) {
            log.error("Import failed for {}", inputFile, e);
            return 1;
        }
    }

    private static int runDownloadImport(String startRaw, String endRaw, Path outputDirectory) {
        Instant start;
        Instant end;
        try {
            start = Instant.parse(startRaw);
            end = Instant.parse(endRaw);
        } catch (DateTimeParseException e) {
            log.error("Range timestamps must use UTC ISO-8601, for example 2024-01-01T00:00:00Z");
            return 2;
        }

        try {
            int maxAttempts = readPositiveInt("GH_DOWNLOAD_MAX_ATTEMPTS", 3);
            int timeoutSeconds = readPositiveInt("GH_DOWNLOAD_TIMEOUT_SECONDS", 120);
            int retryDelaySeconds = readNonNegativeInt("GH_DOWNLOAD_RETRY_DELAY_SECONDS", 2);
            URI baseUri = URI.create(readEnvironment("GH_ARCHIVE_BASE_URL", DEFAULT_ARCHIVE_URL));

            try (ClickHouseWriter writer = new ClickHouseWriter(ClickHouseConfig.fromEnvironment());
                    GhArchiveDownloader downloader = new GhArchiveDownloader(
                            baseUri,
                            maxAttempts,
                            Duration.ofSeconds(timeoutSeconds),
                            Duration.ofSeconds(retryDelaySeconds))) {
                FileImporter importer = createImporter(writer);
                List<Path> files = downloader.downloadRange(start, end, outputDirectory);
                for (Path file : files) {
                    String sourceFile = file.getFileName().toString();
                    String checksum = ChecksumUtils.sha256(file);
                    if (!writer.isCompleted(sourceFile, checksum)) {
                        Instant now = Instant.now();
                        writer.save(ImportFileState.downloaded(
                                sourceFile, checksum, Files.size(file), now));
                    }
                    importAndLog(importer, file);
                }
                log.info("Download-import completed: hours={}, start={}, end={}, directory={}",
                        files.size(), start, end, outputDirectory.toAbsolutePath());
            }
            return 0;
        } catch (IllegalArgumentException e) {
            log.error("Invalid download-import configuration: {}", e.getMessage());
            return 2;
        } catch (Exception e) {
            log.error("Download-import failed for range {} to {}", start, end, e);
            return 1;
        }
    }

    private static FileImporter createImporter(ClickHouseWriter writer) {
        int batchSize = readPositiveInt("GH_IMPORT_BATCH_SIZE", DEFAULT_BATCH_SIZE);
        return new FileImporter(new EventParser(new ObjectMapper()), writer, writer, batchSize);
    }

    private static void importAndLog(FileImporter importer, Path inputFile) throws Exception {
        ImportResult result = importer.importFile(inputFile);
        if (result.skipped()) {
            log.info("Import skipped because this exact file was already completed: {}", result.sourceFile());
        } else {
            log.info(
                    "Import completed: source={}, total={}, valid={}, invalid={}, inserted={}, batches={}, durationMs={}",
                    result.sourceFile(), result.totalRows(), result.validRows(), result.invalidRows(),
                    result.insertedRows(), result.batchCount(), result.duration().toMillis());
        }
    }

    private static int readPositiveInt(String name, int defaultValue) {
        int value = readInt(name, defaultValue);
        if (value <= 0) {
            throw new IllegalArgumentException(name + " must be greater than zero");
        }
        return value;
    }

    private static int readNonNegativeInt(String name, int defaultValue) {
        int value = readInt(name, defaultValue);
        if (value < 0) {
            throw new IllegalArgumentException(name + " must not be negative");
        }
        return value;
    }

    private static int readInt(String name, int defaultValue) {
        String raw = System.getenv(name);
        if (raw == null || raw.isBlank()) {
            return defaultValue;
        }
        try {
            return Integer.parseInt(raw);
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException(name + " must be an integer", e);
        }
    }

    private static String readEnvironment(String name, String defaultValue) {
        String value = System.getenv(name);
        return value == null || value.isBlank() ? defaultValue : value;
    }

    private static void printUsage() {
        log.error("""
                Usage:
                  gradlew run --args=\"import <path-to-json.gz>\"
                  gradlew run --args=\"download-import <start-utc> <end-utc-exclusive> <output-directory>\"
                Example:
                  gradlew run --args=\"download-import 2024-01-01T00:00:00Z 2024-01-01T03:00:00Z data\"""
        );
    }
}
