package dev.sarp.gharchive.service;

import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

public final class GhArchiveDownloader implements AutoCloseable {
    private static final DateTimeFormatter FILE_NAME_FORMAT =
            DateTimeFormatter.ofPattern("yyyy-MM-dd-H'.json.gz'").withZone(ZoneOffset.UTC);

    private final HttpClient client;
    private final URI baseUri;
    private final int maxAttempts;
    private final Duration requestTimeout;
    private final Duration retryDelay;

    public GhArchiveDownloader(URI baseUri, int maxAttempts, Duration requestTimeout, Duration retryDelay) {
        this(HttpClient.newBuilder()
                .connectTimeout(requestTimeout)
                .followRedirects(HttpClient.Redirect.NORMAL)
                .build(), baseUri, maxAttempts, requestTimeout, retryDelay);
    }

    GhArchiveDownloader(
            HttpClient client, URI baseUri, int maxAttempts, Duration requestTimeout, Duration retryDelay) {
        this.client = Objects.requireNonNull(client, "client");
        this.baseUri = normalizeBaseUri(Objects.requireNonNull(baseUri, "baseUri"));
        if (maxAttempts <= 0) {
            throw new IllegalArgumentException("maxAttempts must be greater than zero");
        }
        this.maxAttempts = maxAttempts;
        this.requestTimeout = requirePositive(requestTimeout, "requestTimeout");
        this.retryDelay = requireNonNegative(retryDelay, "retryDelay");
    }

    public List<Path> downloadRange(Instant startInclusive, Instant endExclusive, Path outputDirectory)
            throws IOException, InterruptedException {
        Objects.requireNonNull(startInclusive, "startInclusive");
        Objects.requireNonNull(endExclusive, "endExclusive");
        Objects.requireNonNull(outputDirectory, "outputDirectory");

        requireWholeHour(startInclusive, "startInclusive");
        requireWholeHour(endExclusive, "endExclusive");
        if (!startInclusive.isBefore(endExclusive)) {
            throw new IllegalArgumentException("startInclusive must be before endExclusive");
        }

        Files.createDirectories(outputDirectory);
        List<Path> files = new ArrayList<>();
        for (Instant hour = startInclusive; hour.isBefore(endExclusive); hour = hour.plus(1, ChronoUnit.HOURS)) {
            files.add(downloadHour(hour, outputDirectory));
        }
        return List.copyOf(files);
    }

    public Path downloadHour(Instant hour, Path outputDirectory) throws IOException, InterruptedException {
        Objects.requireNonNull(hour, "hour");
        requireWholeHour(hour, "hour");
        Files.createDirectories(outputDirectory);

        String fileName = FILE_NAME_FORMAT.format(hour);
        Path target = outputDirectory.resolve(fileName);
        if (Files.isRegularFile(target) && Files.size(target) > 0) {
            return target;
        }

        Path partial = outputDirectory.resolve(fileName + ".part");
        Files.deleteIfExists(partial);
        URI source = baseUri.resolve(fileName);
        IOException lastFailure = null;

        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            HttpRequest request = HttpRequest.newBuilder(source)
                    .timeout(requestTimeout)
                    .header("Accept", "application/gzip, application/octet-stream")
                    .GET()
                    .build();

            try {
                HttpResponse<InputStream> response = client.send(request, HttpResponse.BodyHandlers.ofInputStream());
                int status = response.statusCode();
                try (InputStream body = response.body()) {
                    if (status == 200) {
                        Files.copy(body, partial, StandardCopyOption.REPLACE_EXISTING);
                        verifyDownload(partial, response.headers().firstValueAsLong("Content-Length").orElse(-1));
                        moveCompleted(partial, target);
                        return target;
                    }
                }

                if (status == 404) {
                    throw new NonRetryableDownloadException("GH Archive file not found: " + source);
                }
                lastFailure = new IOException("GH Archive returned HTTP " + status + " for " + source);
                if (!isRetryableStatus(status)) {
                    throw new NonRetryableDownloadException(lastFailure.getMessage());
                }
            } catch (NonRetryableDownloadException e) {
                Files.deleteIfExists(partial);
                throw e;
            } catch (IOException e) {
                lastFailure = e;
            }

            Files.deleteIfExists(partial);
            if (attempt < maxAttempts) {
                sleepBeforeRetry();
            }
        }

        throw new IOException("Download failed after " + maxAttempts + " attempt(s): " + source, lastFailure);
    }

    private void sleepBeforeRetry() throws InterruptedException {
        if (!retryDelay.isZero()) {
            Thread.sleep(retryDelay.toMillis());
        }
    }

    private static void verifyDownload(Path partial, long expectedLength) throws IOException {
        long actualLength = Files.size(partial);
        if (actualLength == 0) {
            throw new IOException("Downloaded file is empty: " + partial.getFileName());
        }
        if (expectedLength >= 0 && actualLength != expectedLength) {
            throw new IOException(
                    "Incomplete download for " + partial.getFileName()
                            + ": expected " + expectedLength + " bytes but received " + actualLength);
        }

        try (InputStream input = Files.newInputStream(partial)) {
            int first = input.read();
            int second = input.read();
            if (first != 0x1f || second != 0x8b) {
                throw new IOException("Downloaded file is not gzip data: " + partial.getFileName());
            }
        }
    }

    private static void moveCompleted(Path partial, Path target) throws IOException {
        try {
            Files.move(partial, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } catch (java.nio.file.AtomicMoveNotSupportedException e) {
            Files.move(partial, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static boolean isRetryableStatus(int status) {
        return status == 408 || status == 429 || status >= 500;
    }

    private static void requireWholeHour(Instant value, String name) {
        if (!value.equals(value.truncatedTo(ChronoUnit.HOURS))) {
            throw new IllegalArgumentException(name + " must be aligned to a UTC hour");
        }
    }

    private static Duration requirePositive(Duration value, String name) {
        Objects.requireNonNull(value, name);
        if (value.isZero() || value.isNegative()) {
            throw new IllegalArgumentException(name + " must be greater than zero");
        }
        return value;
    }

    private static Duration requireNonNegative(Duration value, String name) {
        Objects.requireNonNull(value, name);
        if (value.isNegative()) {
            throw new IllegalArgumentException(name + " must not be negative");
        }
        return value;
    }

    private static URI normalizeBaseUri(URI baseUri) {
        String raw = baseUri.toString();
        return URI.create(raw.endsWith("/") ? raw : raw + "/");
    }

    private static final class NonRetryableDownloadException extends IOException {
        private NonRetryableDownloadException(String message) {
            super(message);
        }
    }

    @Override
    public void close() {
        client.close();
    }
}
