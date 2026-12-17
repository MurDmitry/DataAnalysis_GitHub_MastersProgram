package dev.sarp.gharchive.writer;

import java.util.List;

import dev.sarp.gharchive.model.GithubEvent;

public interface DataWriter extends AutoCloseable {
    int writeBatch(List<GithubEvent> events) throws Exception;

    @Override
    default void close() throws Exception {
    }
}
