package dev.sarp.gharchive.service;

import java.io.BufferedWriter;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.GZIPOutputStream;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import dev.sarp.gharchive.model.GithubEvent;
import dev.sarp.gharchive.model.ImportFileState;
import dev.sarp.gharchive.model.ImportResult;
import dev.sarp.gharchive.model.ImportStatus;
import dev.sarp.gharchive.parser.EventParser;
import dev.sarp.gharchive.writer.DataWriter;
import dev.sarp.gharchive.writer.ImportStateStore;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class FileImporterTest {
    @TempDir
    Path tempDirectory;

    @Test
    void importsValidRowsInConfiguredBatches() throws Exception {
        Path file = writeGzip("batch.json.gz", 5_001, false);
        CollectingWriter writer = new CollectingWriter();
        InMemoryStateStore states = new InMemoryStateStore();
        FileImporter importer = importer(writer, states, 5_000);

        ImportResult result = importer.importFile(file);

        assertEquals(5_001, result.totalRows());
        assertEquals(5_001, result.validRows());
        assertEquals(0, result.invalidRows());
        assertEquals(5_001, result.insertedRows());
        assertEquals(2, result.batchCount());
        assertEquals(List.of(5_000, 1), writer.batchSizes);
        assertEquals(ImportStatus.STARTED, states.saved.get(0).status());
        assertEquals(ImportStatus.COMPLETED, states.saved.get(1).status());
    }

    @Test
    void skipsInvalidRowsAndKeepsCountsConsistent() throws Exception {
        Path file = writeGzip("invalid.json.gz", 2, true);
        CollectingWriter writer = new CollectingWriter();
        InMemoryStateStore states = new InMemoryStateStore();

        ImportResult result = importer(writer, states, 100).importFile(file);

        assertEquals(3, result.totalRows());
        assertEquals(2, result.validRows());
        assertEquals(1, result.invalidRows());
        assertEquals(2, result.insertedRows());
        assertEquals(List.of(2), writer.batchSizes);
    }

    @Test
    void skipsFileThatWasAlreadyCompleted() throws Exception {
        Path file = writeGzip("done.json.gz", 1, false);
        CollectingWriter writer = new CollectingWriter();
        InMemoryStateStore states = new InMemoryStateStore();
        states.completed = true;

        ImportResult result = importer(writer, states, 100).importFile(file);

        assertTrue(result.skipped());
        assertTrue(writer.batchSizes.isEmpty());
        assertTrue(states.saved.isEmpty());
    }

    @Test
    void recordsFailedStateWhenWriterFails() throws Exception {
        Path file = writeGzip("failed.json.gz", 1, false);
        InMemoryStateStore states = new InMemoryStateStore();
        DataWriter writer = events -> {
            throw new IllegalStateException("database unavailable");
        };

        assertThrows(IllegalStateException.class, () -> importer(writer, states, 100).importFile(file));
        assertEquals(ImportStatus.FAILED, states.saved.getLast().status());
        assertTrue(states.saved.getLast().errorMessage().contains("database unavailable"));
    }

    private FileImporter importer(DataWriter writer, ImportStateStore states, int batchSize) {
        return new FileImporter(new EventParser(new ObjectMapper()), writer, states, batchSize);
    }

    private Path writeGzip(String name, int validRows, boolean addInvalidRow) throws Exception {
        Path file = tempDirectory.resolve(name);
        try (var output = Files.newOutputStream(file);
                var gzip = new GZIPOutputStream(output);
                var writer = new BufferedWriter(new OutputStreamWriter(gzip, StandardCharsets.UTF_8))) {
            for (int i = 1; i <= validRows; i++) {
                writer.write(validEvent(i));
                writer.newLine();
            }
            if (addInvalidRow) {
                writer.write("{broken");
                writer.newLine();
            }
        }
        return file;
    }

    private static String validEvent(int id) {
        return """
                {"id":"%d","type":"PushEvent","created_at":"2024-01-15T12:30:00Z",\
                "actor":{"id":%d,"login":"user%d"},"repo":{"id":20,"name":"org/repo"},\
                "payload":{}}
                """.formatted(id, id, id).replace("\n", "");
    }

    private static final class CollectingWriter implements DataWriter {
        private final List<Integer> batchSizes = new ArrayList<>();

        @Override
        public int writeBatch(List<GithubEvent> events) {
            batchSizes.add(events.size());
            return events.size();
        }
    }

    private static final class InMemoryStateStore implements ImportStateStore {
        private boolean completed;
        private final List<ImportFileState> saved = new ArrayList<>();

        @Override
        public boolean isCompleted(String sourceFile, String checksum) {
            return completed;
        }

        @Override
        public void save(ImportFileState state) {
            saved.add(state);
        }
    }
}
