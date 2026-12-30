package com.industrialai.kb;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.sun.net.httpserver.HttpExchange;

/**
 * 为真实 BFF 请求提供逐条预期的环回上游应答。
 *
 * <p>应答由用例预先给定，故障和并发顺序受闩锁控制。夹具不实现 Python 的状态机，
 * 每条额外请求都会使脚本失败。
 */
final class WriteContractScript implements AutoCloseable {

    private static final ObjectMapper JSON = new ObjectMapper();

    static final String PRIVATE_MESSAGE = "fixture-upstream-only /synthetic/private";
    private final List<Expected> steps;
    private final AtomicInteger calls = new AtomicInteger();
    private final CountDownLatch firstArrived = new CountDownLatch(1);
    private final CountDownLatch bothArrived;
    private final boolean overlap;
    private final CountDownLatch releaseBody = new CountDownLatch(1);
    private final ConcurrentLinkedQueue<AssertionError> mismatches = new ConcurrentLinkedQueue<>();

    WriteContractScript(boolean overlap, Expected... steps) {
        this.steps = List.of(steps);
        this.overlap = overlap;
        bothArrived = new CountDownLatch(overlap ? 2 : 0);
    }

    void awaitFirst() throws InterruptedException {
        assertThat(firstArrived.await(7, TimeUnit.SECONDS)).as("first outbound write reached the fixture").isTrue();
    }

    void respond(HttpExchange exchange) throws IOException {
        int index = calls.getAndIncrement();
        try (exchange) {
            assertThat(index).as("outbound call number").isLessThan(steps.size());
            Expected step = steps.get(index);
            String trace = verifyRequest(exchange, step, index);
            boolean write = !step.method().equals("GET");
            if (write) {
                firstArrived.countDown();
            }
            if (overlap && write) {
                bothArrived.countDown();
                assertThat(bothArrived.await(4, TimeUnit.SECONDS)).as("both writes were in flight").isTrue();
            }
            respond(exchange, step.reply(), trace);
        } catch (AssertionError mismatch) {
            mismatches.add(mismatch);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IOException("Scripted upstream interrupted", interrupted);
        }
    }

    private static String verifyRequest(HttpExchange exchange, Expected expected, int index) throws IOException {
        var headers = exchange.getRequestHeaders();
        assertThat(exchange.getRequestMethod()).as("method at step %d", index).isEqualTo(expected.method());
        assertThat(exchange.getRequestURI().getPath()).as("path at step %d", index)
                .isEqualTo("/api/v1/dev-kb/knowledge-spaces" + expected.path());
        if (expected.rawQuery() != null) {
            assertThat(exchange.getRequestURI().getRawQuery()).as("raw query at step %d", index)
                    .isEqualTo(expected.rawQuery());
        }
        assertThat(List.of(expected.subject().toString()).equals(headers.get(KbRequest.SUBJECT_HEADER)))
                .as("one correct subject at step %d", index).isTrue();
        assertThat(List.of("Bearer " + expected.delegation()).equals(headers.get("Authorization")))
                .as("one correct delegation at step %d", index).isTrue();
        List<String> key = expected.key() == null ? null : List.of(expected.key().toString());
        assertThat(Objects.equals(key, headers.get("Idempotency-Key"))).as("idempotency key at step %d", index).isTrue();
        byte[] bytes = exchange.getRequestBody().readAllBytes();
        JsonNode body = bytes.length == 0 ? null : JSON.readTree(bytes);
        assertThat(body).as("outbound JSON at step %d", index).isEqualTo(expected.body());
        var traces = headers.get("X-Trace-Id");
        assertThat(traces).as("trace cardinality at step %d", index).hasSize(1);
        return ProtocolJson.uuid(traces.get(0)).toString();
    }

    private void respond(HttpExchange exchange, Reply reply, String trace) throws IOException, InterruptedException {
        if (reply.fault() == Fault.DISCONNECT) {
            return;
        }
        var headers = exchange.getResponseHeaders();
        headers.set("X-Trace-Id", trace);
        headers.set("Content-Type", reply.code() == null ? "application/json" : "application/problem+json");
        if (reply.fault() == Fault.TRUNCATE) {
            exchange.sendResponseHeaders(reply.status(), 64);
            exchange.getResponseBody().write('{');
            exchange.getResponseBody().flush();
            return;
        }
        if (reply.fault() == Fault.STALL) {
            exchange.sendResponseHeaders(reply.status(), 0);
            exchange.getResponseBody().write('{');
            exchange.getResponseBody().flush();
            releaseBody.await(9, TimeUnit.SECONDS);
            return;
        }
        Object data = reply.data();
        if (reply.code() != null) {
            var problem = JSON.createObjectNode()
                    .put("code", reply.code().name()).put("message", PRIVATE_MESSAGE).put("retryable", true);
            problem.putArray("details");
            if (reply.data() instanceof ObjectNode overrides) {
                problem.setAll(overrides);
            }
            data = problem.put("trace_id", trace);
        }
        byte[] json = JSON.writeValueAsBytes(data);
        exchange.sendResponseHeaders(reply.status(), json.length);
        exchange.getResponseBody().write(json);
    }

    @Override
    public void close() {
        releaseBody.countDown();
        verifyConsumed();
    }

    void verifyConsumed() {
        assertThat(mismatches).as("scripted upstream mismatches").isEmpty();
        assertThat(calls.get()).as("exact outbound call count").isEqualTo(steps.size());
    }

    record Expected(String method, String path, UUID subject, String delegation, UUID key, JsonNode body,
            String rawQuery, Reply reply) {
        Expected(String method, String path, UUID subject, String delegation, UUID key, JsonNode body, Reply reply) {
            this(method, path, subject, delegation, key, body, null, reply);
        }
    }

    record Reply(int status, Object data, KbFailure.Code code, Fault fault) {
        static Reply ok(int status, Object data) {
            return new Reply(status, data, null, Fault.NONE);
        }

        static Reply problem(KbFailure.Code code) {
            return new Reply(code.status, null, code, Fault.NONE);
        }

        static Reply problem(KbFailure.Code code, ObjectNode overrides) {
            return new Reply(code.status, overrides, code, Fault.NONE);
        }

        static Reply lost(int status, Fault fault) {
            return new Reply(status, null, null, fault);
        }
    }

    enum Fault { NONE, DISCONNECT, TRUNCATE, STALL }
}
