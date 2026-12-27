package com.industrialai.kb;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.math.BigInteger;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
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

import com.fasterxml.jackson.core.JsonPointer;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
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

    private static final String PATH = "/api/v1/kb/knowledge-spaces";
    private static final UUID KB = UUID.randomUUID();
    private static final UUID SESSION = UUID.randomUUID();
    private static final UUID SUBJECT_A = UUID.randomUUID();
    private static final UUID SUBJECT_B = UUID.randomUUID();
    private static final String BROWSER_A = token();
    private static final String BROWSER_B = token();
    private static final String DELEGATION_A = token();
    private static final String DELEGATION_B = token();
    private static final AtomicReference<Mode> MODE = new AtomicReference<>(Mode.NORMAL);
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
        credentialDirectory = PrivateRegistryTest.privateDirectory(Path.of("target").toAbsolutePath(),
                "kb-test-private-" + UUID.randomUUID());
        registry = credentialDirectory.resolve("registry.json");
        writeRegistry(true);
        upstream = HttpServer.create(new InetSocketAddress(InetAddress.getByAddress(new byte[]{127, 0, 0, 1}), 0), 0);
        upstream.createContext("/api/v1/dev-kb/knowledge-spaces", KbHttpTest::respond);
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
            object.set(property, ProtocolJson.MAPPER.readTree(replacement));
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
        JsonNode data = ProtocolJson.MAPPER.readTree(response.body());
        assertThat(data.path("code").asText()).isEqualTo(code);
        assertThat(ProtocolJson.uuid(data.path("traceId").asText())).isNotNull();
        assertThat(data.path("data").isNull()).isEqualTo(status >= 400);
        return data;
    }

    private static void respond(HttpExchange exchange) throws IOException {
        CALLS.incrementAndGet();
        var requestHeaders = exchange.getRequestHeaders();
        byte[] requestBody = exchange.getRequestBody().readAllBytes();
        JsonNode input = requestBody.length == 0 ? null : ProtocolJson.MAPPER.readTree(requestBody);
        String trace = requestHeaders.getFirst("X-Trace-Id");
        LAST.set(new Forwarded(requestHeaders.get("Authorization"), requestHeaders.get(BrowserRequest.SUBJECT_HEADER),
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
        byte[] serialized = ProtocolJson.MAPPER.writeValueAsBytes(data);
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
            ObjectNode message = ProtocolJson.MAPPER.createObjectNode();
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
        return ProtocolJson.MAPPER.createObjectNode().putPOJO("items", items).putNull("nextCursor");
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
            ProtocolJson.MAPPER.writeValue(pending.toFile(), Map.of("users", users));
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
