package dev.sarp.gharchive.writer;

import dev.sarp.gharchive.model.ImportFileState;

public interface ImportStateStore {
    boolean isCompleted(String sourceFile, String checksum) throws Exception;

    void save(ImportFileState state) throws Exception;
}
