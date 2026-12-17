package dev.sarp.gharchive.parser;

import java.time.Instant;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import dev.sarp.gharchive.model.GithubEvent;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class EventParserTest {
    private EventParser parser;

    @BeforeEach
    void setUp() {
        parser = new EventParser(new ObjectMapper());
    }

    @Test
    void parsesCommonFieldsAndPreservesPayload() throws Exception {
        String json = """
                {
                  "id":"100",
                  "type":"WatchEvent",
                  "created_at":"2024-01-15T12:30:00Z",
                  "actor":{"id":10,"login":"alice"},
                  "repo":{"id":20,"name":"org/repo"},
                  "payload":{"action":"started","extra":{"value":1}}
                }
                """;

        GithubEvent event = parser.parse(json, "2024-01-15-12.json.gz");

        assertEquals("100", event.eventId());
        assertEquals("WatchEvent", event.type());
        assertEquals(Instant.parse("2024-01-15T12:30:00Z"), event.createdAt());
        assertEquals(10, event.actorId());
        assertEquals("alice", event.actorLogin());
        assertEquals(20, event.repoId());
        assertEquals("org/repo", event.repoName());
        assertEquals("started", event.payloadAction());
        assertEquals("2024-01-15-12.json.gz", event.sourceFile());
        assertEquals(1, new ObjectMapper().readTree(event.payloadJson()).path("extra").path("value").asInt());
    }

    @Test
    void acceptsMissingOptionalFields() throws Exception {
        GithubEvent event = parser.parse(validEventWithoutOptionalFields(), "sample.json.gz");

        assertEquals("", event.actorLogin());
        assertEquals("", event.payloadAction());
        assertEquals("{}", event.payloadJson());
    }

    @Test
    void rejectsBrokenJson() {
        assertThrows(JsonProcessingException.class, () -> parser.parse("{broken", "sample.json.gz"));
    }

    @Test
    void rejectsMissingRequiredField() {
        String json = validEventWithoutOptionalFields().replace("\"type\":\"PushEvent\",", "");
        assertThrows(IllegalArgumentException.class, () -> parser.parse(json, "sample.json.gz"));
    }

    @Test
    void rejectsInvalidDate() {
        String json = validEventWithoutOptionalFields().replace(
                "2024-01-15T12:30:00Z", "not-a-date");
        assertThrows(IllegalArgumentException.class, () -> parser.parse(json, "sample.json.gz"));
    }

    private static String validEventWithoutOptionalFields() {
        return """
                {
                  "id":"100",
                  "type":"PushEvent",
                  "created_at":"2024-01-15T12:30:00Z",
                  "actor":{"id":10},
                  "repo":{"id":20,"name":"org/repo"}
                }
                """;
    }
}
