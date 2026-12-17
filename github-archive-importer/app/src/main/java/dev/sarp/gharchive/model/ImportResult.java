package dev.sarp.gharchive.model;

import java.time.Duration;
import java.util.Objects;

public record ImportResult(
        String sourceFile,
        long totalRows,
        long validRows,
        long invalidRows,
        long insertedRows,
        int batchCount,
        boolean skipped,
        Duration duration) {

    public ImportResult {
        Objects.requireNonNull(sourceFile, "sourceFile");
        Objects.requireNonNull(duration, "duration");
    }

    public static ImportResult skipped(String sourceFile) {
        return new ImportResult(sourceFile, 0, 0, 0, 0, 0, true, Duration.ZERO);
    }
}
