package dev.sarp.gharchive.config;

import java.util.Map;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class ClickHouseConfigTest {
    @Test
    void usesLocalDefaults() {
        ClickHouseConfig config = ClickHouseConfig.fromEnvironment(Map.of());

        assertEquals("http://localhost:8123", config.endpoint());
        assertEquals("admin", config.username());
        assertEquals("test", config.password());
        assertEquals("github_data", config.database());
        assertEquals(30, config.timeoutSeconds());
    }

    @Test
    void rejectsInvalidTimeout() {
        assertThrows(IllegalArgumentException.class, () ->
                ClickHouseConfig.fromEnvironment(Map.of("CLICKHOUSE_TIMEOUT_SECONDS", "0")));
    }
}
