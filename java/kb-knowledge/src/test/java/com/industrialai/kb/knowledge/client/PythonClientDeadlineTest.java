package com.industrialai.kb.knowledge.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.stream.IntStream;

import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import org.junit.jupiter.api.Test;

/**
 * 通过真实环回套接字观察整请求取消。
 *
 * <p>八个夹具均刷出有效响应头与部分正文，并在原 socket 上等对端关闭。
 * <p>随后再次同时占满八条连接，验证同一个客户端仍有完整并发容量。
 */
class PythonClientDeadlineTest {

    private static final int CONCURRENCY = 8;
    private static final int SOCKET_LIMIT_MS = 8_000;
    private static final KbRequest INPUT = new KbRequest(null, null, null, 20, null, null);
    private static final DevAccess.Identity IDENTITY = syntheticIdentity();

    private static DevAccess.Identity syntheticIdentity() {
        var identity = mock(DevAccess.Identity.class);
        when(identity.subject()).thenReturn(UUID.randomUUID());
        when(identity.delegationToken()).thenReturn(UUID.randomUUID().toString());
        return identity;
    }

    @Test
    void deadlineClosesEverySlowSocketWithoutRetryAndRestoresAllSlots() throws Exception {
        ExecutorService tasks = Executors.newFixedThreadPool(CONCURRENCY * 2);
        try (var server = new ServerSocket(0, CONCURRENCY, InetAddress.getByName("127.0.0.1"));
                var client = new PythonClient(server.getLocalPort())) {
            server.setSoTimeout(SOCKET_LIMIT_MS);
            exerciseBatch(tasks, server, client, true);
            exerciseBatch(tasks, server, client, false);
            server.setSoTimeout(250);
            assertThatThrownBy(() -> {
                try (var extra = server.accept()) {
                    throw new AssertionError("Unexpected upstream connection from " + extra.getInetAddress());
                }
            }).isInstanceOf(SocketTimeoutException.class);
        } finally {
            tasks.shutdownNow();
            assertThat(tasks.awaitTermination(8, TimeUnit.SECONDS)).isTrue();
        }
    }

    private static void exerciseBatch(ExecutorService tasks, ServerSocket server, PythonClient client, boolean slow)
            throws Exception {
        List<UUID> traces = IntStream.range(0, CONCURRENCY).mapToObj(ignored -> UUID.randomUUID()).toList();
        var arrived = new CountDownLatch(CONCURRENCY);
        List<Future<UUID>> peers = new ArrayList<>();
        List<Future<?>> calls = new ArrayList<>();
        long started = System.nanoTime();
        for (UUID trace : traces) {
            peers.add(tasks.submit(() -> serve(server, arrived, slow)));
            calls.add(tasks.submit(() -> {
                if (slow) {
                    long callStarted = System.nanoTime();
                    var failure = assertThrows(KbFailure.class, () -> client.execute(KbOperation.LIST_SPACES, INPUT,
                            IDENTITY, trace));
                    assertThat(failure.code).isEqualTo(KbFailure.Code.UPSTREAM_TIMEOUT);
                    assertThat(Duration.ofNanos(System.nanoTime() - callStarted))
                            .isGreaterThanOrEqualTo(Duration.ofSeconds(5)).isLessThan(Duration.ofSeconds(7));
                } else {
                    assertThat(client.execute(KbOperation.LIST_SPACES, INPUT, IDENTITY, trace)).isNotNull();
                }
            }));
        }
        assertThat(arrived.await(4, TimeUnit.SECONDS)).as("all upstream requests reached the fixture").isTrue();
        long arrivedMs = Duration.ofNanos(System.nanoTime() - started).toMillis();
        for (Future<?> call : calls) {
            call.get(SOCKET_LIMIT_MS, TimeUnit.MILLISECONDS);
        }
        long returnedMs = Duration.ofNanos(System.nanoTime() - started).toMillis();
        List<UUID> accepted = new ArrayList<>();
        for (Future<UUID> peer : peers) {
            accepted.add(peer.get(SOCKET_LIMIT_MS, TimeUnit.MILLISECONDS));
        }
        assertThat(accepted).containsExactlyInAnyOrderElementsOf(traces);
        long peersDoneMs = Duration.ofNanos(System.nanoTime() - started).toMillis();
        System.out.printf("deadline fixture slow=%s calls=%d arrivedMs=%d returnedMs=%d peersDoneMs=%d%n",
                slow, accepted.size(), arrivedMs, returnedMs, peersDoneMs);
    }

    private static UUID serve(ServerSocket server, CountDownLatch arrived, boolean slow) throws Exception {
        try (Socket peer = server.accept()) {
            peer.setSoTimeout(SOCKET_LIMIT_MS);
            UUID trace = readTrace(peer);
            String body = "{\"items\":[],\"nextCursor\":null}";
            String headers = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Trace-Id: " + trace
                    + "\r\nContent-Length: " + body.length() + "\r\n\r\n";
            var output = peer.getOutputStream();
            if (slow) {
                output.write((headers + "{").getBytes(StandardCharsets.US_ASCII));
                output.flush();
            }
            arrived.countDown();
            assertThat(arrived.await(4, TimeUnit.SECONDS)).isTrue();
            if (slow) {
                try {
                    assertThat(peer.getInputStream().read()).as("cancelled connection reached EOF").isEqualTo(-1);
                } catch (SocketException reset) {
                    // Windows may report a hard close as a connection reset.
                    assertThat(peer.isClosed()).isFalse();
                }
            } else {
                output.write((headers + body).getBytes(StandardCharsets.US_ASCII));
                output.flush();
            }
            return trace;
        }
    }

    private static UUID readTrace(Socket peer) throws IOException {
        var input = new BufferedReader(new InputStreamReader(peer.getInputStream(), StandardCharsets.US_ASCII));
        String trace = null;
        String line;
        while ((line = input.readLine()) != null && !line.isEmpty()) {
            if (line.toLowerCase(Locale.ROOT).startsWith("x-trace-id:")) {
                trace = line.substring("x-trace-id:".length()).strip();
            }
        }
        assertThat(line).as("complete upstream request headers").isEmpty();
        assertThat(trace).isNotNull();
        return UUID.fromString(trace);
    }
}
