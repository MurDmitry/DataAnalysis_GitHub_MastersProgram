package dev.sarp.gharchive.service;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.zip.GZIPOutputStream;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class GhArchiveDownloaderTest {
    @TempDir
    Path tempDirectory;

    @Test
    void retriesServerFailureAndPublishesOnlyCompletedGzip() throws Exception {
        byte[] gzip = gzip("{\"id\":\"1\"}\n");
        AtomicInteger requests = new AtomicInteger();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/2024-01-01-0.json.gz", exchange -> {
            if (requests.incrementAndGet() == 1) {
                exchange.sendResponseHeaders(500, -1);
            } else {
                exchange.sendResponseHeaders(200, gzip.length);
                exchange.getResponseBody().write(gzip);
            }
            exchange.close();
        });
        server.start();

        try (GhArchiveDownloader downloader = downloader(server, 2)) {
            Path downloaded = downloader.downloadHour(Instant.parse("2024-01-01T00:00:00Z"), tempDirectory);

            assertEquals("2024-01-01-0.json.gz", downloaded.getFileName().toString());
            assertArrayEquals(gzip, Files.readAllBytes(downloaded));
            assertFalse(Files.exists(tempDirectory.resolve("2024-01-01-0.json.gz.part")));
            assertEquals(2, requests.get());
        } finally {
            server.stop(0);
        }
    }

    @Test
    void doesNotRetryMissingArchiveHour() throws Exception {
        AtomicInteger requests = new AtomicInteger();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            requests.incrementAndGet();
            exchange.sendResponseHeaders(404, -1);
            exchange.close();
        });
        server.start();

        try (GhArchiveDownloader downloader = downloader(server, 3)) {
            assertThrows(IOException.class, () -> downloader.downloadHour(
                    Instant.parse("2024-01-01T00:00:00Z"), tempDirectory));
            assertEquals(1, requests.get());
        } finally {
            server.stop(0);
        }
    }

    @Test
    void rejectsRangesThatAreNotAlignedToWholeUtcHours() throws Exception {
        try (GhArchiveDownloader downloader = new GhArchiveDownloader(
                URI.create("http://127.0.0.1:1/"), 1, Duration.ofSeconds(1), Duration.ZERO)) {
            assertThrows(IllegalArgumentException.class, () -> downloader.downloadRange(
                    Instant.parse("2024-01-01T00:30:00Z"),
                    Instant.parse("2024-01-01T02:00:00Z"),
                    tempDirectory));
        }
    }

    private static GhArchiveDownloader downloader(HttpServer server, int maxAttempts) {
        return new GhArchiveDownloader(
                URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/"),
                maxAttempts,
                Duration.ofSeconds(3),
                Duration.ZERO);
    }

    private static byte[] gzip(String value) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        try (GZIPOutputStream gzip = new GZIPOutputStream(bytes)) {
            gzip.write(value.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        }
        return bytes.toByteArray();
    }
}
