package com.industrialai.kb;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.math.BigInteger;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.Stream;

import com.fasterxml.jackson.core.JsonPointer;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.WriteContractScript.Expected;
import com.industrialai.kb.WriteContractScript.Fault;
import com.industrialai.kb.WriteContractScript.Reply;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.support.RegistryFixture;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.EnumSource;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

/**
 * 通过本机真实 HTTP 驱动 Spring 和受控的上游协议夹具。
 *
 * <p>用随机的临时凭据检验两跳映射。夹具只用于独立自测，
 * 实际 Python 联调及来源语义需用 A13 切片另行验证。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles("dev")
@DirtiesContext
class KbHttpTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final String PATH = "/api/v1/kb/knowledge-spaces";
    private static final String PAGE_CURSOR = "翻+/%2B?&=# 空";
    private static final String ENCODED_PAGE_CURSOR = "%E7%BF%BB%2B%2F%252B%3F%26%3D%23%20%E7%A9%BA";
    private static final UUID KB = UUID.randomUUID();
    private static final UUID SESSION = UUID.randomUUID();
    private static final UUID SUBJECT_A = UUID.randomUUID();
    private static final UUID SUBJECT_B = UUID.randomUUID();
    private static final String BROWSER_A = token();
    private static final String BROWSER_B = token();
    private static final String DELEGATION_A = token();
    private static final String DELEGATION_B = token();
    private static final AtomicReference<Mode> MODE = new AtomicReference<>(Mode.NORMAL);
    private static final AtomicReference<WriteContractScript> WRITE_SCRIPT = new AtomicReference<>();
    private static final AtomicReference<Forwarded> LAST = new AtomicReference<>();
    private static final AtomicInteger CALLS = new AtomicInteger();
    private static final CountDownLatch RELEASE_INVALID_BODY = new CountDownLatch(1);
    private static final ExecutorService FIXTURE_WORKERS = Executors.newCachedThreadPool();
    private static final HttpClient BROWSER = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();

    private static HttpServer upstream;
    private static Path credentialDirectory;
    private static Path registry;

    @LocalServerPort
    private int port;

    @Autowired
    @Qualifier("requestMappingHandlerMapping")
    private RequestMappingHandlerMapping mappings;

    @DynamicPropertySource
    static void startFixture(DynamicPropertyRegistry properties) throws IOException {
        credentialDirectory = RegistryFixture.privateDirectory(Path.of("target").toAbsolutePath(),
                "kb-test-private-" + UUID.randomUUID());
        registry = credentialDirectory.resolve("registry.json");
        writeRegistry(true);
        upstream = HttpServer.create(new InetSocketAddress(InetAddress.getByAddress(new byte[]{127, 0, 0, 1}), 0), 0);
        upstream.createContext("/api/v1/dev-kb/knowledge-spaces", exchange -> {
            WriteContractScript script = WRITE_SCRIPT.get();
            if (script != null) {
                script.respond(exchange);
            } else {
                respond(exchange);
            }
        });
        upstream.createContext("/redirect-target", exchange -> {
            CALLS.incrementAndGet();
            exchange.close();
        });
        upstream.setExecutor(FIXTURE_WORKERS);
        upstream.start();
        properties.add("KB_DEV_ENABLED", () -> "true");
        properties.add("KB_JAVA_RUNTIME_DIR", () -> credentialDirectory.toString());
        properties.add("KB_JAVA_REGISTRY_FILE", () -> registry.toString());
        properties.add("KB_PYTHON_PORT", () -> upstream.getAddress().getPort());
    }

    @AfterEach
    void resetFixture() throws IOException {
        WRITE_SCRIPT.set(null);
        MODE.set(Mode.NORMAL);
        writeRegistry(true);
    }

    @AfterAll
    static void stopFixture() throws IOException {
        if (upstream != null) {
            upstream.stop(0);
        }
        FIXTURE_WORKERS.shutdownNow();
        if (registry != null) {
            Files.delete(registry);
        }
        if (credentialDirectory != null) {
            Files.delete(credentialDirectory);
        }
    }

    @Test
    void allEightOperationsUseFrozenMethodsDtoAndStatus() throws Exception {
        assertThat(expect(request("GET", PATH, null, BROWSER_A), 200, "OK").path("data").path("items").size())
                .isEqualTo(1);
        assertThat(LAST.get().query).isEqualTo("limit=20");
        String space = PATH + "/" + KB;
        assertThat(expect(request("GET", space, null, BROWSER_A), 200, "OK").path("data").path("status").asText())
                .isEqualTo("AVAILABLE");
        assertThat(expect(request("GET", space + "/sessions", null, BROWSER_A), 200, "OK")
                .path("data").path("items").size()).isZero();
        assertThat(expect(request("POST", space + "/sessions", "{}", BROWSER_A), 201, "OK")
                .path("data").path("sessionId").asText()).isEqualTo(SESSION.toString());
        String messages = space + "/sessions/" + SESSION + "/messages";
        assertThat(expect(request("GET", messages, null, BROWSER_A), 200, "OK").path("data").path("items").size())
                .isEqualTo(1);
        assertThat(expect(request("POST", messages, "{\"question\":\" 冷却检查　\"}", BROWSER_A), 201, "OK")
                .path("data").path("resultStatus").asText()).isEqualTo("ANSWERED");
        assertThat(LAST.get().body.path("question").asText()).isEqualTo("冷却检查");
        assertThat(LAST.get().key).isNotNull();
        String settings = space + "/retrieval-settings";
        assertThat(expect(request("GET", settings, null, BROWSER_A), 200, "OK").path("data").path("topK").asInt())
                .isEqualTo(5);
        assertThat(expect(request("PUT", settings, "{\"topK\":2,\"expectedRevision\":1}", BROWSER_A), 200, "OK")
                .path("data").path("revision").asInt()).isEqualTo(2);
        assertThat(LAST.get().key).isNull();
    }

    @Test
    void openApiMatchesAllEightRegisteredBusinessOperations() throws IOException {
        OpenApiChecks.assertMatches(OpenApiChecks.read(), mappings);
    }

    @Test
    void openApiCheckRejectsRemovedRouteWrongSuccessAndWrongTypedError() throws IOException {
        String sessions = PATH + "/{kbId}/sessions";
        String settings = PATH + "/{kbId}/retrieval-settings";
        var missingRoute = OpenApiChecks.read();
        ((ObjectNode) missingRoute.path("paths").path(sessions)).remove("post");
        assertThatThrownBy(() -> OpenApiChecks.assertMatches(missingRoute, mappings))
                .isInstanceOf(AssertionError.class).hasMessageContaining("OpenAPI method and path set");

        var wrongSuccess = OpenApiChecks.read();
        var responses = (ObjectNode) wrongSuccess.path("paths").path(sessions).path("post").path("responses");
        responses.set("200", responses.remove("201"));
        assertThatThrownBy(() -> OpenApiChecks.assertMatches(wrongSuccess, mappings))
                .isInstanceOf(AssertionError.class).hasMessageContaining("success response for CREATE_SESSION");

        var wrongError = OpenApiChecks.read();
        var invalid = (ObjectNode) wrongError.path("paths").path(settings).path("put").path("responses").path("422");
        invalid.put("$ref", "#/components/responses/BadRequest");
        assertThatThrownBy(() -> OpenApiChecks.assertMatches(wrongError, mappings))
                .isInstanceOf(AssertionError.class).hasMessageContaining("error codes for SAVE_SETTINGS 422");
    }

    @ParameterizedTest(name = "{0}")
    @CsvSource(delimiter = '|', textBlock = """
            Limit 100 to 101 | /components/parameters/Limit/schema/maximum | 101 | Limit maximum
            Idempotency-Key made optional | /components/parameters/IdempotencyKey/required | false | IdempotencyKey required
            Cache-Control enum drift | /components/headers/NoStore/schema/enum | ["private"] | NoStore enum
            Limit type changed | /components/parameters/Limit/schema/type | "string" | Limit type
            Limit maximum as text | /components/parameters/Limit/schema/maximum | "100" | Limit maximum
            Limit minimum lowered | /components/parameters/Limit/schema/minimum | 0 | Limit minimum
            Limit default changed | /components/parameters/Limit/schema/default | 21 | Limit default
            Limit upper boundary made exclusive | /components/parameters/Limit/schema/exclusiveMaximum | true | Limit schema fields
            Limit moved to a header | /components/parameters/Limit/in | "header" | Limit location
            Limit optional flag missing | /components/parameters/Limit/required | REMOVE | Limit required
            Limit definition missing | /components/parameters/Limit | REMOVE | resolved component #/components/parameters/Limit
            Limit reference points to Cursor | /paths/~1api~1v1~1kb~1knowledge-spaces/get/parameters/1/$ref | "#/components/parameters/Cursor" | parameter references for LIST_SPACES
            Idempotency-Key name changed | /components/parameters/IdempotencyKey/name | "X-Idempotency-Key" | IdempotencyKey name
            Idempotency-Key moved to query | /components/parameters/IdempotencyKey/in | "query" | IdempotencyKey location
            Idempotency-Key required as text | /components/parameters/IdempotencyKey/required | "true" | IdempotencyKey required
            Idempotency-Key type changed | /components/parameters/IdempotencyKey/schema/type | "integer" | IdempotencyKey type
            Idempotency-Key UUID format missing | /components/parameters/IdempotencyKey/schema/format | REMOVE | IdempotencyKey format
            Idempotency-Key restricted to an enum | /components/parameters/IdempotencyKey/schema/enum | ["10000000-0000-4000-8000-000000000001"] | IdempotencyKey schema fields
            Idempotency-Key definition missing | /components/parameters/IdempotencyKey | REMOVE | resolved component #/components/parameters/IdempotencyKey
            Idempotency-Key operation reference missing | /paths/~1api~1v1~1kb~1knowledge-spaces~1{kbId}~1sessions/post/parameters/1/$ref | REMOVE | parameter references for CREATE_SESSION
            Cache-Control made optional | /components/headers/NoStore/required | false | NoStore required
            Cache-Control type changed | /components/headers/NoStore/schema/type | "integer" | NoStore type
            Cache-Control accepts an additional value | /components/headers/NoStore/schema/enum | ["no-store","private"] | NoStore enum
            Cache-Control in query location | /components/headers/NoStore/in | "query" | NoStore response header location
            Cache-Control definition missing | /components/headers/NoStore | REMOVE | resolved component #/components/headers/NoStore
            Success Cache-Control header missing | /paths/~1api~1v1~1kb~1knowledge-spaces/get/responses/200/headers/Cache-Control | REMOVE | NoStore reference on Cache-Control for LIST_SPACES 200
            Error Cache-Control points to another header | /components/responses/BadRequest/headers/Cache-Control/$ref | "#/components/headers/RetryAfter" | NoStore reference on Cache-Control
            Error points to an undefined response | /paths/~1api~1v1~1kb~1knowledge-spaces/get/responses/400/$ref | "#/components/responses/Missing" | resolved component #/components/responses/Missing
            Request references a missing schema definition | /components/schemas/CreateSessionRequest | REMOVE | resolved component #/components/schemas/CreateSessionRequest
            """)
    void openApiRejectsSharedDefinitionDrift(String scenario, String path, String replacement, String error)
            throws IOException {
        var spec = OpenApiChecks.read();
        var pointer = JsonPointer.compile(path);
        var object = (ObjectNode) spec.at(pointer.head());
        String property = pointer.last().getMatchingProperty();
        if (replacement.equals("REMOVE")) {
            assertThat(object.remove(property)).as(scenario).isNotNull();
        } else {
            object.set(property, JSON.readTree(replacement));
        }
        assertThatThrownBy(() -> OpenApiChecks.assertMatches(spec, mappings))
                .as(scenario).isInstanceOf(AssertionError.class).hasMessageContaining(error);
    }

    @Test
    void selectsEachDelegationByVerifiedSubjectAndDropsBrowserHeaders() throws Exception {
        for (boolean first : List.of(true, false)) {
            var result = expect(request("GET", PATH + "?cursor=a%2Bb&limit=3", null, first ? BROWSER_A : BROWSER_B)
                    .header("Cookie", "fixture=placeholder")
                    .header("X-Trace-Id", UUID.randomUUID().toString()), 200, "OK");
            Forwarded last = LAST.get();
            assertThat(last.subjects.equals(List.of((first ? SUBJECT_A : SUBJECT_B).toString()))).isTrue();
            assertThat(last.auth.equals(List.of("Bearer " + (first ? DELEGATION_A : DELEGATION_B)))).isTrue();
            assertThat(last.cookie).isNull();
            assertThat(last.userAgent).isNull();
            assertThat(last.trace).isEqualTo(result.path("traceId").asText());
            assertThat(last.query).isEqualTo("cursor=a%2Bb&limit=3");
        }
    }

    @Test
    void reservedIdentityHeaderQueryAndJsonAreRejectedBeforeOutbound() throws Exception {
        int before = CALLS.get();
        expect(request("GET", PATH, null, BROWSER_A).header("x-KB-EXPECTED-subject", ""), 400, "BAD_REQUEST");
        expect(request("GET", PATH + "?x-Kb-Expected-Subject=", null, BROWSER_A), 400, "BAD_REQUEST");
        expect(request("PUT", PATH + "/" + KB + "/retrieval-settings",
                "{\"topK\":2,\"expectedRevision\":1,\"x-Kb-Expected-Subject\":null}", BROWSER_A),
                400, "BAD_REQUEST");
        expect(request("PUT", PATH + "/" + KB + "/retrieval-settings",
                "{\"topK\":{\"x-Kb-Expected-Subject\":null},\"expectedRevision\":1}", BROWSER_A),
                400, "BAD_REQUEST");
        assertThat(CALLS.get()).isEqualTo(before);
    }

    @Test
    void missingInvalidAndRevokedBrowserCredentialsFailClosed() throws Exception {
        int before = CALLS.get();
        expect(request("GET", PATH, null, null), 401, "UNAUTHENTICATED");
        expect(request("GET", PATH, null, DELEGATION_A), 401, "UNAUTHENTICATED");
        writeRegistry(false);
        expect(request("GET", PATH, null, BROWSER_A), 401, "UNAUTHENTICATED");
        expect(request("GET", PATH, null, BROWSER_B), 200, "OK");
        assertThat(CALLS.get()).isEqualTo(before + 1);
    }

    @Test
    void crossSiteRequestNeverGetsCorsPermissionOrUpstreamCall() throws Exception {
        int before = CALLS.get();
        expect(request("GET", PATH, null, BROWSER_A).header("Origin", "https://example.invalid"), 403, "FORBIDDEN");
        expect(request("GET", PATH, null, BROWSER_A).header("Sec-Fetch-Site", "cross-site"), 403, "FORBIDDEN");
        assertThat(CALLS.get()).isEqualTo(before);
    }

    @Test
    void rejectsDuplicateUnknownAndOutOfRangeInput() throws Exception {
        int before = CALLS.get();
        String messages = PATH + "/" + KB + "/sessions/" + SESSION + "/messages";
        String settings = PATH + "/" + KB + "/retrieval-settings";
        expect(request("GET", PATH + "?limit=3&limit=4", null, BROWSER_A), 400, "BAD_REQUEST");
        expect(request("GET", PATH + "?limit=101", null, BROWSER_A), 422, "PARAM_INVALID");
        expect(request("GET", PATH + "/not-a-uuid", null, BROWSER_A), 400, "BAD_REQUEST");
        expect(request("POST", messages, "{\"question\":\"x\",\"question\":\"y\"}", BROWSER_A), 400, "BAD_REQUEST");
        expect(request("POST", messages, "{\"question\":\"　　\"}", BROWSER_A), 422, "PARAM_INVALID");
        expect(request("POST", messages, "{\"question\":\"x\",\"topK\":2}", BROWSER_A), 400, "BAD_REQUEST");
        expect(request("PUT", settings, "{\"topK\":1.0,\"expectedRevision\":1}", BROWSER_A), 422, "PARAM_INVALID");
        expect(request("PUT", settings, "{\"topK\":20,\"expectedRevision\":0}", BROWSER_A), 422, "PARAM_INVALID");
        assertThat(CALLS.get()).isEqualTo(before);
    }

    @Test
    void settingsValidationRejectsDomainValuesBeforeAuthAndKeepsStrictJson() throws Exception {
        int before = CALLS.get();
        String settings = PATH + "/" + KB + "/retrieval-settings";
        for (String json : List.of(
                "{\"topK\":0,\"expectedRevision\":1}", "{\"topK\":21,\"expectedRevision\":1}",
                "{\"topK\":2,\"expectedRevision\":-1}", "{\"topK\":2,\"expectedRevision\":0}",
                "{\"topK\":4294967298,\"expectedRevision\":1}", "{\"topK\":true,\"expectedRevision\":1}",
                "{\"topK\":2,\"expectedRevision\":1e0}", "{\"topK\":2,\"expectedRevision\":\"1\"}",
                "{\"topK\":2}")) {
            JsonNode error = expect(request("PUT", settings, json, BROWSER_A), 422, "PARAM_INVALID");
            assertThat(error.path("message").asText()).isEqualTo(KbFailure.Code.PARAM_INVALID.message);
        }
        expect(request("PUT", settings, "{\"topK\":2,\"topK\":3,\"expectedRevision\":1}", BROWSER_A),
                400, "BAD_REQUEST");
        expect(request("PUT", settings, "{\"topK\":2,\"expectedRevision\":1,\"extra\":true}", BROWSER_A),
                400, "BAD_REQUEST");
        expect(request("PUT", settings, "{\"topK\":21,\"expectedRevision\":1}", null), 422, "PARAM_INVALID");
        expect(request("PUT", settings, "{\"topK\":2,\"expectedRevision\":1}", null), 401, "UNAUTHENTICATED");
        assertThat(CALLS.get()).isEqualTo(before);

        var revision = new BigInteger("18446744073709551616");
        for (int topK : List.of(1, 20)) {
            String json = "{\"topK\":%d,\"expectedRevision\":%s}".formatted(topK, revision);
            JsonNode data = expect(request("PUT", settings, json, BROWSER_A), 200, "OK").path("data");
            assertThat(data.path("topK").asInt()).isEqualTo(topK);
            assertThat(data.path("revision").bigIntegerValue()).isEqualTo(revision.add(BigInteger.ONE));
            assertThat(LAST.get().body.path("expectedRevision").bigIntegerValue()).isEqualTo(revision);
        }
        assertThat(CALLS.get()).isEqualTo(before + 2);
    }

    @Test
    void mapsInternalAuthenticationFailureWithoutLeakingProblem() throws Exception {
        MODE.set(Mode.INTERNAL_AUTH);
        for (String method : List.of("GET", "POST")) {
            JsonNode error = expect(request(method, PATH + "/" + KB + "/sessions",
                    method.equals("POST") ? "{}" : null, BROWSER_A), 503, "UPSTREAM_UNAVAILABLE");
            assertThat(error.path("data").isNull()).isTrue();
            assertThat(error.path("message").asText()).doesNotContain("fixture-internal");
        }
    }

    @Test
    void preservesConfiguredDomainErrorsAndRetryAfter() throws Exception {
        MODE.set(Mode.NOT_FOUND);
        expect(request("GET", PATH + "/" + KB, null, BROWSER_B), 404, "NOT_FOUND");
        MODE.set(Mode.REVISION);
        expect(request("PUT", PATH + "/" + KB + "/retrieval-settings",
                "{\"topK\":2,\"expectedRevision\":1}", BROWSER_A), 409, "REVISION_CONFLICT");
        MODE.set(Mode.RATE);
        var response = send(request("POST", PATH + "/" + KB + "/sessions", "{}", BROWSER_A));
        assertThat(response.statusCode()).isEqualTo(429);
        assertThat(response.headers().firstValue("Retry-After")).contains("2");
    }

    @Test
    void validatesZeroHitsAndRejectsMissingSourcesAndWrongContext() throws Exception {
        String messages = PATH + "/" + KB + "/sessions/" + SESSION + "/messages";
        MODE.set(Mode.EMPTY);
        JsonNode data = expect(request("POST", messages, "{\"question\":\"冷却检查\"}", BROWSER_A), 201, "OK").path("data");
        assertThat(data.path("resultStatus").asText()).isEqualTo("NO_RESULTS");
        assertThat(data.path("segments").size()).isZero();
        MODE.set(Mode.NO_SOURCE);
        expect(request("POST", messages, "{\"question\":\"冷却检查\"}", BROWSER_A), 502, "UPSTREAM_ERROR");
        MODE.set(Mode.WRONG_KB);
        expect(request("GET", PATH + "/" + KB, null, BROWSER_A), 502, "UPSTREAM_ERROR");
        MODE.set(Mode.WRONG_TRACE);
        expect(request("GET", PATH, null, BROWSER_A), 502, "UPSTREAM_ERROR");
    }

    @Test
    void redirectIsNotFollowedAndTheRequestIsSentOnce() throws Exception {
        int before = CALLS.get();
        MODE.set(Mode.REDIRECT);
        expect(request("GET", PATH, null, BROWSER_A), 502, "UPSTREAM_ERROR");
        assertThat(CALLS.get()).isEqualTo(before + 1);
    }

    @Test
    void distinguishesClosedConnectionFromMalformedUpstreamBody() throws Exception {
        int before = CALLS.get();
        MODE.set(Mode.DISCONNECT);
        expect(request("GET", PATH, null, BROWSER_A), 503, "UPSTREAM_UNAVAILABLE");
        MODE.set(Mode.MALFORMED);
        expect(request("GET", PATH, null, BROWSER_A), 502, "UPSTREAM_ERROR");
        assertThat(CALLS.get()).isEqualTo(before + 2);
    }

    @Test
    void wholeResponseDeadlineCancelsSlowUpstreamWithoutRetry() throws Exception {
        int before = CALLS.get();
        MODE.set(Mode.SLOW);
        long started = System.nanoTime();
        expect(request("POST", PATH + "/" + KB + "/sessions", "{}", BROWSER_A), 504, "UPSTREAM_TIMEOUT");
        assertThat(Duration.ofNanos(System.nanoTime() - started)).isLessThan(Duration.ofSeconds(7));
        assertThat(CALLS.get()).isEqualTo(before + 1);
    }

    @Test
    void rejectsInvalidTraceWithoutWaitingForTheUnfinishedBody() throws Exception {
        int before = CALLS.get();
        MODE.set(Mode.WRONG_TRACE_WITH_STALLED_BODY);
        try {
            expect(request("POST", PATH + "/" + KB + "/sessions", "{}", BROWSER_A), 502, "UPSTREAM_ERROR");
            assertThat(CALLS.get()).isEqualTo(before + 1);
        } finally {
            RELEASE_INVALID_BODY.countDown();
        }
    }

    @Test
    void healthDoesNotUseCredentialsOrCallPython() throws Exception {
        int before = CALLS.get();
        var answer = send(request("GET", "/actuator/health", null, null));
        assertThat(answer.statusCode()).isEqualTo(200);
        assertThat(answer.body()).isEqualTo("{\"status\":\"UP\"}");
        assertThat(CALLS.get()).isEqualTo(before);
    }

    @Test
    void writeReliabilityCreatesAndReplaysSessionsInTheCorrectSubjectScope() throws Exception {
        String path = "/" + KB + "/sessions";
        UUID key = UUID.randomUUID();
        UUID nextKey = UUID.randomUUID();
        var own = sessionData(SESSION);
        var other = sessionData(UUID.randomUUID());
        var next = sessionData(UUID.randomUUID()).put("createdAt", "2026-12-26T00:00:01Z");
        try (var script = writeScript(true,
                writes("POST", path, BROWSER_A, key, "{}", Reply.ok(201, own)),
                writes("POST", path, BROWSER_A, key, "{}", Reply.ok(201, own)),
                writes("POST", path, BROWSER_B, key, "{}", Reply.ok(201, other)),
                writes("POST", path, BROWSER_A, nextKey, "{}", Reply.ok(201, next)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, page(List.of(next, own)))),
                writes("GET", path, BROWSER_B, null, null, Reply.ok(200, page(List.of(other)))))) {
            var pending = BROWSER.sendAsync(writeRequest("POST", path, "{}", BROWSER_A, key).build(),
                    HttpResponse.BodyHandlers.ofString());
            script.awaitFirst();
            var duplicate = writeSuccess(send(writeRequest("POST", path, "{}", BROWSER_A, key)), 201);
            var first = writeSuccess(pending.get(8, TimeUnit.SECONDS), 201);
            assertThat(duplicate.path("data")).isEqualTo(first.path("data"));
            assertThat(duplicate.path("traceId")).isNotEqualTo(first.path("traceId"));
            assertWriteError(send(writeRequest("POST", path, "{\"title\":\"额外字段\"}", BROWSER_A, key)),
                    KbFailure.Code.BAD_REQUEST);
            var isolated = writeSuccess(send(writeRequest("POST", path, "{}", BROWSER_B, key)), 201);
            assertThat(isolated.at("/data/sessionId")).isNotEqualTo(first.at("/data/sessionId"));
            var different = writeSuccess(send(writeRequest("POST", path, "{}", BROWSER_A, nextKey)), 201);
            assertThat(different.at("/data/sessionId")).isNotEqualTo(first.at("/data/sessionId"));
            assertHistory(path, BROWSER_A, List.of(different.path("data"), first.path("data")));
            assertHistory(path, BROWSER_B, List.of(isolated.path("data")));
        }
    }

    @Test
    void writeReliabilityPreservesAskReplayAndRejectsConflictAndCrossSubjectAccess() throws Exception {
        String path = "/" + KB + "/sessions/" + SESSION + "/messages";
        UUID key = UUID.randomUUID();
        String body = "{\"question\":\"故障记录\"}";
        String different = "{\"question\":\"另一问题\"}";
        var original = messageData("故障记录");
        try (var script = writeScript(true,
                writes("POST", path, BROWSER_A, key, body, Reply.ok(201, original)),
                writes("POST", path, BROWSER_A, key, body, Reply.problem(KbFailure.Code.REQUEST_IN_PROGRESS)),
                writes("POST", path, BROWSER_A, key, body, Reply.ok(201, original)),
                writes("POST", path, BROWSER_A, key, different, Reply.problem(KbFailure.Code.IDEMPOTENCY_CONFLICT)),
                writes("POST", path, BROWSER_B, key, body, Reply.problem(KbFailure.Code.NOT_FOUND)),
                writes("GET", path, BROWSER_B, null, null, Reply.problem(KbFailure.Code.NOT_FOUND)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, page(List.of(original)))))) {
            var pending = BROWSER.sendAsync(writeRequest("POST", path, body, BROWSER_A, key).build(),
                    HttpResponse.BodyHandlers.ofString());
            script.awaitFirst();
            assertWriteError(send(writeRequest("POST", path, body, BROWSER_A, key)), KbFailure.Code.REQUEST_IN_PROGRESS);
            var first = writeSuccess(pending.get(8, TimeUnit.SECONDS), 201);
            var replay = writeSuccess(send(writeRequest("POST", path, "{\"question\":\" 故障记录　\"}", BROWSER_A, key)), 201);
            assertThat(replay.path("data")).isEqualTo(first.path("data"));
            assertThat(replay.path("traceId")).isNotEqualTo(first.path("traceId"));
            assertWriteError(send(writeRequest("POST", path, different, BROWSER_A, key)), KbFailure.Code.IDEMPOTENCY_CONFLICT);
            assertWriteError(send(writeRequest("POST", path, body, BROWSER_B, key)), KbFailure.Code.NOT_FOUND);
            assertWriteError(send(writeRequest("GET", path, null, BROWSER_B, null)), KbFailure.Code.NOT_FOUND);
            assertHistory(path, BROWSER_A, List.of(first.path("data")));
        }
    }

    @ParameterizedTest
    @CsvSource({"DISCONNECT, UPSTREAM_UNAVAILABLE", "TRUNCATE, UPSTREAM_ERROR"})
    void writeReliabilityReadsCommittedAskAfterLostResponseWithoutReplaying(Fault fault, KbFailure.Code error)
            throws Exception {
        String path = "/" + KB + "/sessions/" + SESSION + "/messages";
        UUID key = UUID.randomUUID();
        String body = "{\"question\":\"故障记录\"}";
        var original = messageData("故障记录");
        try (var script = writeScript(false,
                writes("POST", path, BROWSER_A, key, body, Reply.lost(201, fault)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, page(List.of(original)))))) {
            var lost = send(writeRequest("POST", path, body, BROWSER_A, key));
            script.awaitFirst();
            assertWriteError(lost, error);
            assertHistory(path, BROWSER_A, List.of(original));
        }
    }

    @Test
    void writeReliabilityForwardsExplicitSameKeyRetryWhenFixtureConfirmsNoCommit() throws Exception {
        String path = "/" + KB + "/sessions/" + SESSION + "/messages";
        UUID key = UUID.randomUUID();
        String body = "{\"question\":\"故障记录\"}";
        /*
         * 场景前提是夹具已另行确认首笔瞬时失败发生在提交前。空页可能来自分页或权限过滤，
         * 因而只验证显式回读转发。测试客户端在同一上游运行中以原主体、库、会话、键和正文
         * 主动重发一次，用来验证 BFF 按调用转发。
         */
        try (var script = writeScript(false,
                writes("POST", path, BROWSER_A, key, body, Reply.lost(201, Fault.DISCONNECT)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, page(List.of()))),
                writes("POST", path, BROWSER_A, key, body, Reply.ok(201, messageData("故障记录"))))) {
            var lost = send(writeRequest("POST", path, body, BROWSER_A, key));
            script.awaitFirst();
            assertWriteError(lost, KbFailure.Code.UPSTREAM_UNAVAILABLE);
            assertHistory(path, BROWSER_A, List.of());
            writeSuccess(send(writeRequest("POST", path, body, BROWSER_A, key)), 201);
        }
    }

    @Test
    void writeReliabilityForwardsConcurrentSettingsCasAndExplicitReadback() throws Exception {
        String path = "/" + KB + "/retrieval-settings";
        String first = "{\"topK\":20,\"expectedRevision\":1}";
        String second = "{\"topK\":1,\"expectedRevision\":1}";
        var initial = settingsData(5, 1);
        var saved = settingsData(20, 2);
        try (var script = writeScript(true,
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, initial)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, initial)),
                writes("PUT", path, BROWSER_A, null, first, Reply.ok(200, saved)),
                writes("PUT", path, BROWSER_A, null, second, Reply.problem(KbFailure.Code.REVISION_CONFLICT)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, saved)),
                writes("GET", path, BROWSER_B, null, null, Reply.ok(200, initial)))) {
            assertThat(readSettings(path, BROWSER_A)).isEqualTo(initial);
            assertThat(readSettings(path, BROWSER_A)).isEqualTo(initial);
            var pending = BROWSER.sendAsync(writeRequest("PUT", path, first, BROWSER_A, null).build(),
                    HttpResponse.BodyHandlers.ofString());
            script.awaitFirst();
            assertWriteError(send(writeRequest("PUT", path, second, BROWSER_A, null)), KbFailure.Code.REVISION_CONFLICT);
            var response = writeSuccess(pending.get(8, TimeUnit.SECONDS), 200);
            assertThat(response.path("data")).isEqualTo(saved);
            assertThat(readSettings(path, BROWSER_A)).isEqualTo(saved);
            assertThat(readSettings(path, BROWSER_B)).isEqualTo(initial);
        }
    }

    @Test
    void writeReliabilityDoesNotReplayTimedOutSettingsWriteAndReturnsActualReadback() throws Exception {
        String path = "/" + KB + "/retrieval-settings";
        String first = "{\"topK\":20,\"expectedRevision\":1}";
        String second = "{\"topK\":1,\"expectedRevision\":2}";
        var afterTimeout = settingsData(20, 2);
        var next = settingsData(1, 3);
        var later = settingsData(2, 4);
        try (var script = writeScript(false,
                writes("PUT", path, BROWSER_A, null, first, Reply.lost(200, Fault.STALL)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, afterTimeout)),
                writes("PUT", path, BROWSER_A, null, second, Reply.ok(200, next)),
                writes("GET", path, BROWSER_A, null, null, Reply.problem(KbFailure.Code.UPSTREAM_UNAVAILABLE)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, later)))) {
            var timedOut = send(writeRequest("PUT", path, first, BROWSER_A, null));
            script.awaitFirst();
            assertWriteError(timedOut, KbFailure.Code.UPSTREAM_TIMEOUT);
            assertThat(readSettings(path, BROWSER_A)).isEqualTo(afterTimeout);
            assertThat(writeSuccess(send(writeRequest("PUT", path, second, BROWSER_A, null)), 200).path("data"))
                    .isEqualTo(next);
            assertWriteError(send(writeRequest("GET", path, null, BROWSER_A, null)), KbFailure.Code.UPSTREAM_UNAVAILABLE);
            assertThat(readSettings(path, BROWSER_A)).isEqualTo(later);
        }
    }

    @ParameterizedTest
    @CsvSource({
        "POST, /sessions, {}, REVISION_CONFLICT",
        "PUT, /retrieval-settings, '{\"topK\":2,\"expectedRevision\":1}', IDEMPOTENCY_CONFLICT",
        "PUT, /retrieval-settings, '{\"topK\":2,\"expectedRevision\":1}', REQUEST_IN_PROGRESS"
    })
    void writeReliabilityRejectsAnUpstreamConflictOutsideTheOperation(String method, String suffix, String body,
            KbFailure.Code upstreamCode) throws Exception {
        String path = "/" + KB + suffix;
        UUID key = method.equals("POST") ? UUID.randomUUID() : null;
        try (var script = writeScript(false, writes(method, path, BROWSER_A, key, body, Reply.problem(upstreamCode)))) {
            var response = send(writeRequest(method, path, body, BROWSER_A, key));
            script.awaitFirst();
            assertWriteError(response, KbFailure.Code.UPSTREAM_ERROR);
        }
    }

    @ParameterizedTest(name = "{0} receives {1} and responds {2}")
    @MethodSource("remainingWriteConflictCases")
    void writeConflictReviewMapsAndSanitizesEachRemainingCombination(KbOperation operation,
            KbFailure.Code upstreamCode, KbFailure.Code expectedCode) throws Exception {
        String path = switch (operation) {
            case LIST_SPACES -> "";
            case GET_SPACE -> "/" + KB;
            case LIST_SESSIONS, CREATE_SESSION -> "/" + KB + "/sessions";
            case LIST_MESSAGES, ASK_QUESTION -> messagesPath();
            case GET_SETTINGS -> "/" + KB + "/retrieval-settings";
            case SAVE_SETTINGS -> throw new IllegalArgumentException("SAVE_SETTINGS conflicts are already covered");
        };
        String body = switch (operation) {
            case CREATE_SESSION -> "{}";
            case ASK_QUESTION -> "{\"question\":\"冲突验证\"}";
            default -> null;
        };
        UUID key = body == null ? null : UUID.randomUUID();
        String privateMessageId = UUID.randomUUID().toString();
        String privateExcerpt = "合成上游冲突正文";
        var problemFields = JSON.createObjectNode().put("message", privateExcerpt);
        problemFields.putObject("data").put("messageId", privateMessageId).put("text", privateExcerpt);
        try (var script = writeScript(false, writes(operation.method, path, BROWSER_A, key, body,
                Reply.problem(upstreamCode, problemFields)))) {
            assertNoStaleFields(send(writeRequest(operation.method, path, body, BROWSER_A, key)), expectedCode,
                    privateExcerpt, privateMessageId, KB.toString(), SESSION.toString(), SUBJECT_A.toString());
            script.verifyConsumed();
        }
    }

    private static Stream<Arguments> remainingWriteConflictCases() {
        var postCases = Stream.of(
                Arguments.of(KbOperation.ASK_QUESTION, KbFailure.Code.REVISION_CONFLICT, KbFailure.Code.UPSTREAM_ERROR),
                Arguments.of(KbOperation.CREATE_SESSION, KbFailure.Code.IDEMPOTENCY_CONFLICT, KbFailure.Code.IDEMPOTENCY_CONFLICT),
                Arguments.of(KbOperation.CREATE_SESSION, KbFailure.Code.REQUEST_IN_PROGRESS, KbFailure.Code.REQUEST_IN_PROGRESS));
        var getCases = Stream.of(KbOperation.LIST_SPACES, KbOperation.GET_SPACE, KbOperation.LIST_SESSIONS,
                        KbOperation.LIST_MESSAGES, KbOperation.GET_SETTINGS)
                .flatMap(operation -> Stream.of(KbFailure.Code.REVISION_CONFLICT,
                                KbFailure.Code.IDEMPOTENCY_CONFLICT, KbFailure.Code.REQUEST_IN_PROGRESS)
                        .map(code -> Arguments.of(operation, code, KbFailure.Code.UPSTREAM_ERROR)));
        return Stream.concat(postCases, getCases);
    }

    private static WriteContractScript writeScript(boolean overlap, Expected... steps) {
        var script = new WriteContractScript(overlap, steps);
        assertThat(WRITE_SCRIPT.compareAndSet(null, script)).isTrue();
        return script;
    }

    private static Expected writes(String method, String path, String browser, UUID key, String body, Reply reply)
            throws IOException {
        boolean first = BROWSER_A.equals(browser);
        return new Expected(method, path, first ? SUBJECT_A : SUBJECT_B, first ? DELEGATION_A : DELEGATION_B,
                key, body == null ? null : JSON.readTree(body), reply);
    }

    private HttpRequest.Builder writeRequest(String method, String path, String body, String browser, UUID key) {
        var outgoing = request(method, PATH + path, body, browser);
        if (key != null) {
            outgoing.setHeader("Idempotency-Key", key.toString());
        }
        return outgoing;
    }

    private static ObjectNode sessionData(UUID session) {
        return JSON.createObjectNode().put("sessionId", session.toString())
                .put("kbId", KB.toString()).put("createdAt", "2026-12-26T00:00:00Z");
    }

    private static ObjectNode messageData(String question) {
        var message = sessionData(SESSION).put("messageId", UUID.randomUUID().toString()).put("question", question)
                .put("answerMode", "EXTRACTIVE").put("resultStatus", "NO_RESULTS")
                .put("appliedTopK", 1).put("settingsRevision", 2);
        message.putArray("segments");
        return message;
    }

    private static ObjectNode settingsData(int topK, int revision) {
        return JSON.createObjectNode().put("kbId", KB.toString()).put("topK", topK).put("revision", revision);
    }

    private void assertHistory(String path, String browser, List<JsonNode> items) throws Exception {
        var response = writeSuccess(send(writeRequest("GET", path, null, browser, null)), 200);
        assertThat(response.at("/data/items")).containsExactlyElementsOf(items);
    }

    private JsonNode readSettings(String path, String browser) throws Exception {
        return writeSuccess(send(writeRequest("GET", path, null, browser, null)), 200).path("data");
    }

    private static JsonNode writeSuccess(HttpResponse<String> response, int status) throws IOException {
        assertThat(response.statusCode()).isEqualTo(status);
        assertThat(response.headers().firstValue("Cache-Control")).contains("no-store");
        var body = JSON.readTree(response.body());
        assertThat(body.path("code").textValue()).isEqualTo("OK");
        assertThat(ProtocolJson.uuid(body.path("traceId").textValue())).isNotNull();
        assertThat(body.path("data").isObject()).isTrue();
        return body;
    }

    private static void assertWriteError(HttpResponse<String> response, KbFailure.Code code) throws IOException {
        assertThat(response.statusCode()).as(code.name()).isEqualTo(code.status);
        assertThat(response.headers().firstValue("Cache-Control")).contains("no-store");
        assertThat(response.body()).doesNotContain(WriteContractScript.PRIVATE_MESSAGE);
        var envelope = JSON.readTree(response.body());
        assertThat(envelope.path("code").textValue()).isEqualTo(code.name());
        assertThat(envelope.path("message").textValue()).isEqualTo(code.message);
        assertThat(envelope.path("data").isNull()).isTrue();
        assertThat(ProtocolJson.uuid(envelope.path("traceId").textValue())).isNotNull();
    }

    @ParameterizedTest
    @CsvSource({
        "detail, PARAM_INVALID",
        "history, SPACE_UNAVAILABLE",
        "history, CAPACITY_LIMIT",
        "spaces, NOT_FOUND"
    })
    void readBoundaryRejectsErrorsOutsideTheOperation(String target, KbFailure.Code code) throws Exception {
        String path = switch (target) {
            case "detail" -> "/" + KB;
            case "history" -> messagesPath();
            case "spaces" -> "";
            default -> throw new IllegalArgumentException(target);
        };
        try (var script = writeScript(false, writes("GET", path, BROWSER_A, null, null, Reply.problem(code)))) {
            assertWriteError(send(writeRequest("GET", path, null, BROWSER_A, null)), KbFailure.Code.UPSTREAM_ERROR);
            script.verifyConsumed();
        }
    }

    @ParameterizedTest
    @CsvSource({
        "POST, '手册(/synthetic/private.txt)'",
        "GET, '手册：C:/synthetic/private.txt'",
        "GET, '手册【\\\\synthetic\\private.txt】'"
    })
    void readBoundaryRejectsSystemPathsInsideSourceLocators(String method, String locator) throws Exception {
        String path = messagesPath();
        UUID key = method.equals("POST") ? UUID.randomUUID() : null;
        String body = key == null ? null : "{\"question\":\"核对来源\"}";
        var message = answerData(locator, "合成段落");
        Reply reply = key == null ? Reply.ok(200, page(List.of(message))) : Reply.ok(201, message);
        try (var script = writeScript(false, writes(method, path, BROWSER_A, key, body, reply))) {
            var response = send(writeRequest(method, path, body, BROWSER_A, key));
            assertWriteError(response, KbFailure.Code.UPSTREAM_ERROR);
            assertThat(response.body()).doesNotContain(message.path("messageId").textValue(), "合成段落");
            script.verifyConsumed();
        }
    }

    @Test
    void readBoundaryProjectsSpaceDetailsAndMasksRevokedOrUnknownSpaces() throws Exception {
        String path = "/" + KB;
        String unknown = "/" + UUID.randomUUID();
        var available = JSON.createObjectNode().put("kbId", KB.toString()).put("name", "合成目录")
                .put("status", "AVAILABLE").put("canAsk", true).put("canConfigure", false);
        var unavailable = available.deepCopy().put("status", "UNAVAILABLE").put("canAsk", false);
        var withInternalFields = available.deepCopy().put("ownerId", SUBJECT_A.toString());
        var oldProblem = JSON.createObjectNode().put("message", available.path("name").textValue());
        oldProblem.set("data", withInternalFields);
        try (var script = writeScript(false,
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, withInternalFields)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, unavailable)),
                writes("GET", path, BROWSER_A, null, null, Reply.problem(KbFailure.Code.NOT_FOUND, oldProblem)),
                writes("GET", unknown, BROWSER_B, null, null, Reply.problem(KbFailure.Code.NOT_FOUND)))) {
            assertThat(writeSuccess(send(writeRequest("GET", path, null, BROWSER_A, null)), 200).path("data"))
                    .isEqualTo(available);
            assertThat(writeSuccess(send(writeRequest("GET", path, null, BROWSER_A, null)), 200).path("data"))
                    .isEqualTo(unavailable);
            var revoked = send(writeRequest("GET", path, null, BROWSER_A, null));
            assertNoStaleFields(revoked, KbFailure.Code.NOT_FOUND, "合成目录", KB.toString(), SUBJECT_A.toString());
            var missing = send(writeRequest("GET", unknown, null, BROWSER_B, null));
            assertNoStaleFields(missing, KbFailure.Code.NOT_FOUND, unknown.substring(1));
            script.verifyConsumed();
        }
    }

    @Test
    void readBoundaryPreservesAuthorizedSourcesAndDropsRevokedHistoryAndProblemData() throws Exception {
        String path = messagesPath();
        UUID key = UUID.randomUUID();
        String question = "{\"question\":\"核对来源\"}";
        var answer = answerData("样例/低压:L1-L2", "旧合成首段").put("appliedTopK", 2);
        var older = answerData("检修记录:L3-L4", "旧合成第二段").put("createdAt", "2026-12-25T23:59:59Z");
        answer.withArray("segments").add(older.at("/segments/0").deepCopy());
        var upstreamAnswer = answer.deepCopy().put("ownerId", SUBJECT_A.toString());
        ((ObjectNode) upstreamAnswer.at("/segments/0/source")).put("downloadUrl", "/synthetic/internal");
        ((ObjectNode) upstreamAnswer.at("/segments/1")).put("debug", "合成内部标记");
        var stale = JSON.createObjectNode().put("message", "旧合成首段");
        stale.set("data", upstreamAnswer);
        var nonemptyDetails = stale.deepCopy();
        nonemptyDetails.withArray("details").add(upstreamAnswer);
        String[] sensitive = {"旧合成首段", "旧合成第二段", "核对来源", "样例/低压:L1-L2", "/synthetic/internal",
                KB.toString(), SESSION.toString(), SUBJECT_A.toString(), answer.path("messageId").textValue(),
                answer.at("/segments/0/source/documentId").textValue(), answer.at("/segments/0/source/chunkId").textValue()};
        try (var script = writeScript(false,
                writes("POST", path, BROWSER_A, key, question, Reply.ok(201, upstreamAnswer)),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, page(List.of(upstreamAnswer, older)))),
                writes("GET", path, BROWSER_A, null, null, Reply.ok(200, page(List.of()))),
                writes("GET", path, BROWSER_A, null, null, Reply.problem(KbFailure.Code.FORBIDDEN, stale)),
                writes("GET", path, BROWSER_A, null, null, Reply.problem(KbFailure.Code.NOT_FOUND, nonemptyDetails)),
                writes("POST", path, BROWSER_A, key, question, Reply.problem(KbFailure.Code.NOT_FOUND, stale)))) {
            assertThat(writeSuccess(send(writeRequest("POST", path, question, BROWSER_A, key)), 201).path("data"))
                    .isEqualTo(answer);
            assertHistory(path, BROWSER_A, List.of(answer, older));
            var filtered = writeSuccess(send(writeRequest("GET", path, null, BROWSER_A, null)), 200);
            assertThat(filtered.at("/data/items")).isEqualTo(JSON.createArrayNode());
            assertThat(filtered.at("/data/nextCursor").isNull()).isTrue();
            assertNoStaleFields(send(writeRequest("GET", path, null, BROWSER_A, null)), KbFailure.Code.FORBIDDEN, sensitive);
            assertNoStaleFields(send(writeRequest("GET", path, null, BROWSER_A, null)), KbFailure.Code.UPSTREAM_ERROR, sensitive);
            assertNoStaleFields(send(writeRequest("POST", path, question, BROWSER_A, key)), KbFailure.Code.NOT_FOUND, sensitive);
            script.verifyConsumed();
        }
    }

    private static void assertNoStaleFields(HttpResponse<String> response, KbFailure.Code code, String... stale)
            throws IOException {
        assertWriteError(response, code);
        assertThat(JSON.readTree(response.body()).properties()).extracting(Map.Entry::getKey)
                .containsExactlyInAnyOrder("code", "message", "data", "traceId");
        assertThat(response.body()).doesNotContain(stale);
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SPACES", "LIST_SESSIONS", "LIST_MESSAGES"})
    void paginationFollowsTwoPagesAndTransmitsOpaqueCursorExactlyOnce(KbOperation operation) throws Exception {
        String path = paginationPath(operation);
        var firstItem = paginationItem(operation, "合成第一页");
        var secondItem = paginationItem(operation, "合成第二页");
        String upstreamQuery = "cursor=" + ENCODED_PAGE_CURSOR + "&limit=1";
        try (var script = writeScript(false,
                pageRequest(path, BROWSER_A, "limit=1", pageReply(List.of(firstItem), PAGE_CURSOR)),
                pageRequest(path, BROWSER_A, upstreamQuery, pageReply(List.of(secondItem), null)))) {
            var first = writeSuccess(send(writeRequest("GET", path + "?limit=1", null, BROWSER_A, null)), 200);
            assertPaginationPage(first.path("data"), firstItem, PAGE_CURSOR);
            String cursor = first.at("/data/nextCursor").textValue();
            String nextPath = path + "?limit=1&cursor=" + URLEncoder.encode(cursor, StandardCharsets.UTF_8);
            var second = writeSuccess(send(writeRequest("GET", nextPath, null, BROWSER_A, null)), 200);
            assertPaginationPage(second.path("data"), secondItem, null);
            assertThat(first.path("traceId")).isNotEqualTo(second.path("traceId"));
            script.verifyConsumed();
        }
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SPACES", "LIST_SESSIONS", "LIST_MESSAGES"})
    void paginationReauthenticatesAndSanitizesExpiredOrWrongDomainCursor(KbOperation operation) throws Exception {
        String path = paginationPath(operation);
        var item = paginationItem(operation, "合成受限条目");
        var problem = JSON.createObjectNode().put("message", "合成上游分页诊断 " + PAGE_CURSOR);
        problem.putObject("data").set("previousPage", page(List.of(item)).put("nextCursor", PAGE_CURSOR));
        var rejected = Reply.problem(KbFailure.Code.BAD_REQUEST, problem);
        String upstreamQuery = "cursor=" + ENCODED_PAGE_CURSOR + "&limit=1";
        String next = path + "?" + upstreamQuery;
        try (var script = writeScript(false,
                pageRequest(path, BROWSER_A, "limit=1", pageReply(List.of(item), PAGE_CURSOR)),
                pageRequest(path, BROWSER_A, upstreamQuery, rejected),
                pageRequest(path, BROWSER_B, upstreamQuery, rejected))) {
            var first = writeSuccess(send(writeRequest("GET", path + "?limit=1", null, BROWSER_A, null)), 200);
            assertPaginationPage(first.path("data"), item, PAGE_CURSOR);

            // 分别模拟原主体的游标过期和另一主体的游标错域。Java 不解释游标的含义。
            assertNoStaleFields(send(writeRequest("GET", next, null, BROWSER_A, null)), KbFailure.Code.BAD_REQUEST,
                    "合成上游分页诊断", "合成受限条目", PAGE_CURSOR, SUBJECT_A.toString(), KB.toString(), SESSION.toString());
            writeRegistry(false);
            assertNoStaleFields(send(writeRequest("GET", next, null, BROWSER_A, null)), KbFailure.Code.UNAUTHENTICATED,
                    "合成受限条目", PAGE_CURSOR, SUBJECT_A.toString(), KB.toString(), SESSION.toString());
            assertNoStaleFields(send(writeRequest("GET", next, null, BROWSER_B, null)), KbFailure.Code.BAD_REQUEST,
                    "合成上游分页诊断", "合成受限条目", PAGE_CURSOR, SUBJECT_A.toString(), KB.toString(), SESSION.toString());
            script.verifyConsumed();
        }
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SPACES", "LIST_SESSIONS", "LIST_MESSAGES"})
    void paginationEnforcesCursorLengthAndLimitBoundaries(KbOperation operation) throws Exception {
        String path = paginationPath(operation);
        String longest = "x".repeat(512);
        var empty = pageReply(List.of(), null);
        var item = paginationItem(operation, "合成边界条目");
        try (var script = writeScript(false,
                pageRequest(path, BROWSER_A, "cursor=x&limit=20", empty),
                pageRequest(path, BROWSER_A, "cursor=" + longest + "&limit=100", pageReply(List.of(item), longest)))) {
            var defaultLimit = writeSuccess(send(writeRequest("GET", path + "?cursor=x", null, BROWSER_A, null)), 200);
            assertPaginationPage(defaultLimit.path("data"), null, null);
            var upperBounds = writeSuccess(send(writeRequest("GET", path + "?limit=100&cursor=" + longest,
                    null, BROWSER_A, null)), 200);
            assertPaginationPage(upperBounds.path("data"), item, longest);
            for (String query : List.of("limit=0", "limit=101")) {
                assertWriteError(send(writeRequest("GET", path + "?" + query, null, BROWSER_A, null)),
                        KbFailure.Code.PARAM_INVALID);
            }
            for (String query : List.of("cursor=", "cursor=" + longest + "x")) {
                assertWriteError(send(writeRequest("GET", path + "?" + query, null, BROWSER_A, null)),
                        KbFailure.Code.BAD_REQUEST);
            }
            script.verifyConsumed();
        }
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SPACES", "LIST_SESSIONS", "LIST_MESSAGES"})
    void paginationRejectsNonCanonicalLimitsBeforeDelegation(KbOperation operation) throws Exception {
        String path = paginationPath(operation);
        int before = CALLS.get();
        for (String limit : List.of("01", "0001", "%30%31", "0100", "1000")) {
            assertWriteError(send(writeRequest("GET", path + "?limit=" + limit, null, BROWSER_A, null)),
                    KbFailure.Code.PARAM_INVALID);
        }
        assertThat(CALLS.get()).isEqualTo(before);
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SPACES", "LIST_SESSIONS", "LIST_MESSAGES"})
    void paginationRejectsReversedOrDuplicateItemsWithoutLeakingPartialPages(KbOperation operation) throws Exception {
        String path = paginationPath(operation);
        String id = switch (operation) {
            case LIST_SPACES -> "kbId";
            case LIST_SESSIONS -> "sessionId";
            case LIST_MESSAGES -> "messageId";
            default -> throw new IllegalArgumentException(operation.name());
        };
        // 两个 UUID 分列最高位两侧。库按规范文本升序，同刻的会话和问答按标识倒序。
        String low = "7fffffff-ffff-4fff-8fff-ffffffffffff";
        String high = "80000000-0000-4000-8000-000000000000";
        var first = paginationItem(operation, "合成首项").put(id, operation == KbOperation.LIST_SPACES ? low : high);
        var second = paginationItem(operation, "合成次项").put(id, operation == KbOperation.LIST_SPACES ? high : low);
        try (var script = writeScript(false,
                pageRequest(path, BROWSER_A, "limit=2", pageReply(List.of(first, second), PAGE_CURSOR)),
                pageRequest(path, BROWSER_A, "limit=2", pageReply(List.of(second, first), PAGE_CURSOR)),
                pageRequest(path, BROWSER_A, "limit=2", pageReply(List.of(first, first), PAGE_CURSOR)))) {
            var data = writeSuccess(send(writeRequest("GET", path + "?limit=2", null, BROWSER_A, null)), 200).path("data");
            assertThat(data.path("items")).containsExactly(first, second);
            assertThat(data.path("nextCursor").textValue()).isEqualTo(PAGE_CURSOR);
            for (int i = 0; i < 2; i++) {
                assertNoStaleFields(send(writeRequest("GET", path + "?limit=2", null, BROWSER_A, null)),
                        KbFailure.Code.UPSTREAM_ERROR, "合成首项", "合成次项", low, high, PAGE_CURSOR);
            }
            script.verifyConsumed();
        }
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SPACES", "LIST_SESSIONS", "LIST_MESSAGES"})
    void paginationRejectsPagesWithTooManyItemsOrInvalidNextCursor(KbOperation operation) throws Exception {
        String path = paginationPath(operation);
        var item = paginationItem(operation, "合成待抑制条目");
        var another = paginationItem(operation, "合成溢出条目");
        var twoItems = page(List.of(item, another));
        var malformed = List.of(
                twoItems,
                page(List.of(item)).put("nextCursor", ""),
                page(List.of(item)).put("nextCursor", "x".repeat(513)),
                page(List.of(item)).put("nextCursor", 1),
                page(List.of(item)).without("nextCursor"));
        Expected[] responses = malformed.stream()
                .map(body -> pageRequest(path, BROWSER_A, "limit=1", Reply.ok(200, body))).toArray(Expected[]::new);
        try (var script = writeScript(false, responses)) {
            for (int i = 0; i < malformed.size(); i++) {
                assertNoStaleFields(send(writeRequest("GET", path + "?limit=1", null, BROWSER_A, null)),
                        KbFailure.Code.UPSTREAM_ERROR, "合成待抑制条目", "合成溢出条目", KB.toString(), SESSION.toString());
            }
            script.verifyConsumed();
        }
    }

    private static String paginationPath(KbOperation operation) {
        return switch (operation) {
            case LIST_SPACES -> "";
            case LIST_SESSIONS -> "/" + KB + "/sessions";
            case LIST_MESSAGES -> messagesPath();
            default -> throw new IllegalArgumentException(operation.name());
        };
    }

    private static ObjectNode paginationItem(KbOperation operation, String label) {
        return switch (operation) {
            case LIST_SPACES -> JSON.createObjectNode()
                    .put("kbId", UUID.randomUUID().toString()).put("name", label)
                    .put("status", "AVAILABLE").put("canAsk", true).put("canConfigure", false);
            case LIST_SESSIONS -> sessionData(UUID.randomUUID());
            case LIST_MESSAGES -> messageData(label);
            default -> throw new IllegalArgumentException(operation.name());
        };
    }

    private static Expected pageRequest(String path, String browser, String rawQuery, Reply reply) {
        boolean first = BROWSER_A.equals(browser);
        return new Expected("GET", path, first ? SUBJECT_A : SUBJECT_B, first ? DELEGATION_A : DELEGATION_B,
                null, null, rawQuery, reply);
    }

    private static Reply pageReply(List<?> items, String cursor) {
        return Reply.ok(200, page(items).put("nextCursor", cursor));
    }

    private static void assertPaginationPage(JsonNode data, JsonNode item, String cursor) {
        assertThat(data.properties()).extracting(Map.Entry::getKey).containsExactlyInAnyOrder("items", "nextCursor");
        var expectedItems = JSON.createArrayNode();
        if (item != null) {
            expectedItems.add(item);
        }
        assertThat(data.path("items")).isEqualTo(expectedItems);
        if (cursor == null) {
            assertThat(data.path("nextCursor").isNull()).isTrue();
        } else {
            assertThat(data.path("nextCursor").textValue()).isEqualTo(cursor);
        }
    }

    private static String messagesPath() {
        return "/" + KB + "/sessions/" + SESSION + "/messages";
    }

    private static ObjectNode answerData(String locator, String text) {
        var message = messageData("核对来源").put("resultStatus", "ANSWERED");
        message.withArray("segments").addObject().put("text", text).putObject("source")
                .put("documentId", UUID.randomUUID().toString()).put("documentVersion", 1)
                .put("chunkId", UUID.randomUUID().toString()).put("locator", locator);
        return message;
    }

    private HttpRequest.Builder request(String method, String path, String body, String token) {
        var result = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(8))
                .method(method, body == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofString(body));
        if (token != null) {
            result.header("Authorization", "Bearer " + token);
        }
        if (body != null) {
            result.header("Content-Type", "application/json");
        }
        if (method.equals("POST")) {
            result.header("Idempotency-Key", UUID.randomUUID().toString());
        }
        return result;
    }

    private static HttpResponse<String> send(HttpRequest.Builder request) throws IOException, InterruptedException {
        return BROWSER.send(request.build(), HttpResponse.BodyHandlers.ofString());
    }

    private static JsonNode expect(HttpRequest.Builder request, int status, String code) throws Exception {
        var response = send(request);
        assertThat(response.statusCode()).isEqualTo(status);
        assertThat(response.headers().firstValue("Cache-Control")).contains("no-store");
        JsonNode data = JSON.readTree(response.body());
        assertThat(data.path("code").asText()).isEqualTo(code);
        assertThat(ProtocolJson.uuid(data.path("traceId").asText())).isNotNull();
        assertThat(data.path("data").isNull()).isEqualTo(status >= 400);
        return data;
    }

    private static void respond(HttpExchange exchange) throws IOException {
        CALLS.incrementAndGet();
        var requestHeaders = exchange.getRequestHeaders();
        byte[] requestBody = exchange.getRequestBody().readAllBytes();
        JsonNode input = requestBody.length == 0 ? null : JSON.readTree(requestBody);
        String trace = requestHeaders.getFirst("X-Trace-Id");
        LAST.set(new Forwarded(requestHeaders.get("Authorization"), requestHeaders.get(KbRequest.SUBJECT_HEADER),
                requestHeaders.getFirst("Cookie"), requestHeaders.getFirst("User-Agent"), trace,
                requestHeaders.getFirst("Idempotency-Key"), exchange.getRequestURI().getRawQuery(), input));
        Mode mode = MODE.get();
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        boolean wrongTrace = mode == Mode.WRONG_TRACE || mode == Mode.WRONG_TRACE_WITH_STALLED_BODY;
        exchange.getResponseHeaders().set("X-Trace-Id", wrongTrace ? UUID.randomUUID().toString() : trace);
        if (mode == Mode.DISCONNECT || mode == Mode.MALFORMED) {
            if (mode == Mode.MALFORMED) {
                exchange.sendResponseHeaders(200, 1);
                exchange.getResponseBody().write('{');
            }
            exchange.close();
            return;
        }
        if (mode == Mode.REDIRECT) {
            exchange.getResponseHeaders().set("Location", "/redirect-target");
            exchange.sendResponseHeaders(307, -1);
            exchange.close();
            return;
        }
        if (mode == Mode.WRONG_TRACE_WITH_STALLED_BODY) {
            exchange.sendResponseHeaders(201, 0);
            try {
                exchange.getResponseBody().write('{');
                exchange.getResponseBody().flush();
                RELEASE_INVALID_BODY.await(10, TimeUnit.SECONDS);
            } catch (InterruptedException stop) {
                Thread.currentThread().interrupt();
            } finally {
                exchange.close();
            }
            return;
        }
        if (mode == Mode.SLOW) {
            exchange.sendResponseHeaders(201, 0);
            try {
                exchange.getResponseBody().write('{');
                exchange.getResponseBody().flush();
                Thread.sleep(8_000);
            } catch (InterruptedException stop) {
                Thread.currentThread().interrupt();
            } finally {
                exchange.close();
            }
            return;
        }
        Object data;
        int status;
        if (mode == Mode.INTERNAL_AUTH || mode == Mode.REVISION || mode == Mode.NOT_FOUND || mode == Mode.RATE) {
            status = switch (mode) {
                case INTERNAL_AUTH -> 401;
                case NOT_FOUND -> 404;
                case RATE -> 429;
                default -> 409;
            };
            String code = switch (mode) {
                case INTERNAL_AUTH -> "INTERNAL_AUTH_FAILED";
                case NOT_FOUND -> "NOT_FOUND";
                case RATE -> "CAPACITY_LIMIT";
                default -> "REVISION_CONFLICT";
            };
            if (mode == Mode.RATE) {
                exchange.getResponseHeaders().set("Retry-After", "2");
            }
            data = Map.of("trace_id", trace, "code", code, "message", "fixture-internal",
                    "retryable", mode == Mode.RATE, "details", List.of());
        } else {
            String method = exchange.getRequestMethod();
            status = method.equals("POST") ? 201 : 200;
            data = success(exchange.getRequestURI().getPath(), method, input, mode);
        }
        byte[] serialized = JSON.writeValueAsBytes(data);
        exchange.sendResponseHeaders(status, serialized.length);
        try (var stream = exchange.getResponseBody()) {
            stream.write(serialized);
        }
    }

    private static Object success(String path, String method, JsonNode body, Mode mode) {
        String now = "2026-12-26T00:00:00Z";
        String kbId = (mode == Mode.WRONG_KB ? UUID.randomUUID() : KB).toString();
        if (path.endsWith("/retrieval-settings")) {
            var revision = method.equals("PUT")
                    ? body.path("expectedRevision").bigIntegerValue().add(BigInteger.ONE) : BigInteger.ONE;
            return Map.of("kbId", kbId, "topK", method.equals("PUT") ? body.path("topK").intValue() : 5,
                    "revision", revision);
        }
        if (path.endsWith("/messages")) {
            ObjectNode message = JSON.createObjectNode();
            message.put("messageId", UUID.randomUUID().toString()).put("sessionId", SESSION.toString()).put("kbId", kbId)
                    .put("createdAt", now).put("question", "冷却检查").put("answerMode", "EXTRACTIVE")
                    .put("resultStatus", mode == Mode.EMPTY ? "NO_RESULTS" : "ANSWERED")
                    .put("appliedTopK", 5).put("settingsRevision", 1);
            var items = message.putArray("segments");
            if (mode != Mode.EMPTY) {
                var segment = items.addObject().put("text", "冷却检查");
                if (mode != Mode.NO_SOURCE) {
                    segment.putObject("source").put("documentId", UUID.randomUUID().toString())
                            .put("documentVersion", 1).put("chunkId", UUID.randomUUID().toString()).put("locator", "第 1 行");
                }
            }
            return method.equals("GET") ? page(List.of(message)) : message;
        }
        if (path.endsWith("/sessions")) {
            return method.equals("GET") ? page(List.of())
                    : Map.of("sessionId", SESSION.toString(), "kbId", kbId, "createdAt", now);
        }
        var space = Map.of("kbId", kbId, "name", "本机知识库", "status", "AVAILABLE", "canAsk", true, "canConfigure", true);
        return path.endsWith("/knowledge-spaces") ? page(List.of(space)) : space;
    }

    private static ObjectNode page(List<?> items) {
        return JSON.createObjectNode().putPOJO("items", items).putNull("nextCursor");
    }

    private static void writeRegistry(boolean aActive) throws IOException {
        Instant now = Instant.now();
        var users = List.of(
                Map.of("subject", SUBJECT_A, "browser", credential(BROWSER_A, "kb-bff", aActive, now),
                        "delegation", credential(DELEGATION_A, "kb-python", true, now)),
                Map.of("subject", SUBJECT_B, "browser", credential(BROWSER_B, "kb-bff", true, now),
                        "delegation", credential(DELEGATION_B, "kb-python", true, now)));
        Path pending = Files.createTempFile(credentialDirectory, "registry-", ".pending");
        try {
            JSON.writeValue(pending.toFile(), Map.of("users", users));
            Files.move(pending, registry, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(pending);
        }
    }

    private static Map<String, ?> credential(String token, String audience, boolean active, Instant now) {
        return Map.of("token", token, "audience", audience, "active", active, "purpose", "kb-local-development",
                "notBefore", now.minusSeconds(60).toString(), "expiresAt", now.plusSeconds(1800).toString());
    }

    private static String token() {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private enum Mode {
        NORMAL, INTERNAL_AUTH, NOT_FOUND, REVISION, RATE, EMPTY, NO_SOURCE, WRONG_KB, WRONG_TRACE, REDIRECT,
        WRONG_TRACE_WITH_STALLED_BODY, DISCONNECT, MALFORMED, SLOW
    }

    private record Forwarded(List<String> auth, List<String> subjects, String cookie, String userAgent, String trace,
            String key, String query, JsonNode body) {
    }
}
