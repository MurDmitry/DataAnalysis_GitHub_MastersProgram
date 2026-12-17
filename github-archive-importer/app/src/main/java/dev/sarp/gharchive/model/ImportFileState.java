package dev.sarp.gharchive.model;

import java.time.Instant;
import java.util.Objects;

public record ImportFileState(
        String sourceFile,
        String checksum,
        long fileSize,
        ImportStatus status,
        long totalRows,
        long validRows,
        long invalidRows,
        long insertedRows,
        String errorMessage,
        Instant startedAt,
        Instant updatedAt) {

    public ImportFileState {
        Objects.requireNonNull(sourceFile, "sourceFile");
        Objects.requireNonNull(checksum, "checksum");
        Objects.requireNonNull(status, "status");
        Objects.requireNonNull(errorMessage, "errorMessage");
        Objects.requireNonNull(startedAt, "startedAt");
        Objects.requireNonNull(updatedAt, "updatedAt");
    }

    public static ImportFileState downloaded(String sourceFile, String checksum, long fileSize, Instant now) {
        return new ImportFileState(
                sourceFile, checksum, fileSize, ImportStatus.DOWNLOADED,
                0, 0, 0, 0, "", now, now);
    }

    public static ImportFileState started(String sourceFile, String checksum, long fileSize, Instant now) {
        return new ImportFileState(
                sourceFile, checksum, fileSize, ImportStatus.STARTED,
                0, 0, 0, 0, "", now, now);
    }

    public static ImportFileState completed(
            String sourceFile, String checksum, long fileSize, ImportResult result,
            Instant startedAt, Instant now) {
        return new ImportFileState(
                sourceFile, checksum, fileSize, ImportStatus.COMPLETED,
                result.totalRows(), result.validRows(), result.invalidRows(), result.insertedRows(),
                "", startedAt, now);
    }

    public static ImportFileState failed(
            String sourceFile, String checksum, long fileSize,
            long totalRows, long validRows, long invalidRows, long insertedRows,
            String errorMessage, Instant startedAt, Instant now) {
        return new ImportFileState(
                sourceFile, checksum, fileSize, ImportStatus.FAILED,
                totalRows, validRows, invalidRows, insertedRows,
                errorMessage == null ? "" : errorMessage, startedAt, now);
    }
}
