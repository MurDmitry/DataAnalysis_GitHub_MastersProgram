package dev.sarp.gharchive.parser;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Objects;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import dev.sarp.gharchive.model.GithubEvent;

public final class EventParser {
    private final ObjectMapper mapper;

    public EventParser(ObjectMapper mapper) {
        this.mapper = Objects.requireNonNull(mapper, "mapper");
    }

    public GithubEvent parse(String line, String sourceFile) throws JsonProcessingException {
        JsonNode event = mapper.readTree(line);
        if (event == null || !event.isObject()) {
            throw new IllegalArgumentException("Event must be a JSON object");
        }

        String type = requiredText(event, "type");
        String eventId = requiredText(event, "id");
        Instant createdAt;
        try {
            createdAt = Instant.parse(requiredText(event, "created_at"));
        } catch (DateTimeParseException e) {
            throw new IllegalArgumentException("Invalid created_at", e);
        }
        long repoId = requiredPositiveLong(event.path("repo"), "id", "repo.id");
        String repoName = requiredText(event.path("repo"), "name", "repo.name");
        long actorId = requiredPositiveLong(event.path("actor"), "id", "actor.id");
        String actorLogin = optionalText(event.path("actor"), "login");

        JsonNode payload = event.path("payload");
        if (payload.isMissingNode() || payload.isNull()) {
            payload = mapper.createObjectNode();
        }
        String payloadAction = optionalText(payload, "action");
        String payloadJson = mapper.writeValueAsString(payload);

        return new GithubEvent(
                eventId, type, createdAt, repoId, repoName, actorId,
                actorLogin, payloadAction, payloadJson, sourceFile);
    }

    private static String requiredText(JsonNode parent, String field) {
        return requiredText(parent, field, field);
    }

    private static String requiredText(JsonNode parent, String field, String displayName) {
        JsonNode node = parent.path(field);
        if (!node.isTextual() || node.asText().isBlank()) {
            throw new IllegalArgumentException("Invalid " + displayName);
        }
        return node.asText();
    }

    private static long requiredPositiveLong(JsonNode parent, String field, String displayName) {
        JsonNode node = parent.path(field);
        if (!node.isIntegralNumber() || !node.canConvertToLong() || node.asLong() <= 0) {
            throw new IllegalArgumentException("Invalid " + displayName);
        }
        return node.asLong();
    }

    private static String optionalText(JsonNode parent, String field) {
        JsonNode node = parent.path(field);
        return node.isTextual() ? node.asText() : "";
    }
}
