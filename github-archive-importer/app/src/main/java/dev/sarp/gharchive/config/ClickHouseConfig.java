package dev.sarp.gharchive.config;

import java.util.Map;
import java.util.Objects;

public record ClickHouseConfig(
        String endpoint,
        String username,
        String password,
        String database,
        int timeoutSeconds) {

    public ClickHouseConfig {
        endpoint = requireText(endpoint, "endpoint");
        username = requireText(username, "username");
        password = Objects.requireNonNull(password, "password");
        database = requireText(database, "database");
        if (timeoutSeconds <= 0) {
            throw new IllegalArgumentException("timeoutSeconds must be greater than zero");
        }
    }

    public static ClickHouseConfig fromEnvironment() {
        return fromEnvironment(System.getenv());
    }

    public static ClickHouseConfig fromEnvironment(Map<String, String> environment) {
        Objects.requireNonNull(environment, "environment");
        return new ClickHouseConfig(
                valueOrDefault(environment, "CLICKHOUSE_URL", "http://localhost:8123"),
                valueOrDefault(environment, "CLICKHOUSE_USER", "admin"),
                valueOrDefault(environment, "CLICKHOUSE_PASSWORD", "test"),
                valueOrDefault(environment, "CLICKHOUSE_DATABASE", "github_data"),
                positiveInt(environment, "CLICKHOUSE_TIMEOUT_SECONDS", 30));
    }

    private static String valueOrDefault(Map<String, String> environment, String key, String defaultValue) {
        String value = environment.get(key);
        return value == null || value.isBlank() ? defaultValue : value;
    }

    private static int positiveInt(Map<String, String> environment, String key, int defaultValue) {
        String raw = environment.get(key);
        if (raw == null || raw.isBlank()) {
            return defaultValue;
        }
        try {
            int parsed = Integer.parseInt(raw);
            if (parsed <= 0) {
                throw new IllegalArgumentException(key + " must be greater than zero");
            }
            return parsed;
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException(key + " must be a positive integer", e);
        }
    }

    private static String requireText(String value, String name) {
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException(name + " must not be blank");
        }
        return value;
    }
}
