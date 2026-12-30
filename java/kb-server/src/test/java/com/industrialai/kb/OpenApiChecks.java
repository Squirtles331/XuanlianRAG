package com.industrialai.kb;

import static com.industrialai.kb.knowledge.exception.KbFailure.Code.BAD_REQUEST;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.CAPACITY_LIMIT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.FORBIDDEN;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.IDEMPOTENCY_CONFLICT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.INTERNAL_ERROR;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.NOT_FOUND;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.PARAM_INVALID;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.REQUEST_IN_PROGRESS;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.REVISION_CONFLICT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.SPACE_UNAVAILABLE;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UNAUTHENTICATED;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_ERROR;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_TIMEOUT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_UNAVAILABLE;
import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.util.Arrays;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.BooleanNode;
import com.fasterxml.jackson.databind.node.IntNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;

/**
 * 将随应用打包的 OpenAPI 与启动后真实注册的业务接口对照。
 *
 * <p>核对公开方法、路径、业务结果及内部转发元数据。使用本地资源和安全 YAML 解析，
 * 所有引用只从当前文档解析，健康探针单独验证。
 */
public final class OpenApiChecks {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final String PUBLIC_PREFIX = "/api/v1/kb/knowledge-spaces";
    private static final String SCHEMAS = "#/components/schemas/";
    private static final String PARAMS = "#/components/parameters/";
    private static final UUID KB = UUID.fromString("10000000-0000-4000-8000-000000000001");
    private static final UUID SESSION = UUID.fromString("10000000-0000-4000-8000-000000000002");

    private OpenApiChecks() {
    }

    public static ObjectNode read() throws IOException {
        var loader = new LoaderOptions();
        loader.setAllowDuplicateKeys(false);
        try (var stream = OpenApiChecks.class.getResourceAsStream("/openapi.yaml")) {
            assertThat(stream).as("packaged OpenAPI").isNotNull();
            Object content = new Yaml(new SafeConstructor(loader)).load(stream);
            return JSON.valueToTree(content);
        }
    }

    public static void assertMatches(ObjectNode spec, RequestMappingHandlerMapping mvc) {
        Map<Route, String> registered = new HashMap<>();
        mvc.getHandlerMethods().forEach((mapping, handler) -> {
            for (String path : mapping.getPatternValues()) {
                if (path.startsWith("/api/v1/kb/")) {
                    assertThat(mapping.getMethodsCondition().getMethods()).as(path).hasSize(1);
                    var verb = mapping.getMethodsCondition().getMethods().iterator().next().name();
                    assertThat(registered.put(new Route(verb, path), handler.getMethod().getName())).isNull();
                }
            }
        });
        Map<Route, JsonNode> documented = new HashMap<>();
        spec.path("paths").properties().forEach(item -> {
            if (!item.getKey().equals("/actuator/health")) {
                item.getValue().properties().forEach(method -> documented.put(
                        new Route(method.getKey().toUpperCase(Locale.ROOT), item.getKey()), method.getValue()));
            }
        });
        assertThat(registered).hasSize(8);
        assertThat(documented.keySet()).as("OpenAPI method and path set")
                .containsExactlyInAnyOrderElementsOf(registered.keySet());

        for (KbOperation operation : KbOperation.values()) {
            String upstream = operation.upstreamPath(KB, SESSION);
            String prefix = "/api/v1/dev-kb/knowledge-spaces";
            assertThat(upstream).startsWith(prefix);
            String suffix = upstream.substring(prefix.length())
                    .replace(KB.toString(), "{kbId}").replace(SESSION.toString(), "{sessionId}");
            Route route = new Route(operation.method, PUBLIC_PREFIX + suffix);
            JsonNode contract = documented.get(route);
            assertThat(contract).as("documented operation for %s", operation).isNotNull();
            assertThat(contract.path("operationId").asText()).as("operationId for %s", operation)
                    .isEqualTo(registered.get(route));
            assertOperation(spec, operation, suffix, contract);
        }
        JsonNode settings = spec.at("/components/schemas/SaveSettingsRequest");
        assertThat(settings.at("/additionalProperties").asBoolean(true)).isFalse();
        Set<String> required = new HashSet<>();
        settings.path("required").forEach(field -> required.add(field.asText()));
        assertThat(required).containsExactlyInAnyOrder("topK", "expectedRevision");
        assertThat(settings.at("/properties/topK/type").asText()).isEqualTo("integer");
        assertThat(settings.at("/properties/topK/minimum").asInt()).isEqualTo(1);
        assertThat(settings.at("/properties/topK/maximum").asInt()).isEqualTo(20);
        assertThat(settings.at("/properties/expectedRevision/type").asText()).isEqualTo("integer");
        assertThat(settings.at("/properties/expectedRevision/minimum").asInt()).isEqualTo(1);
    }

    private static void assertOperation(ObjectNode spec, KbOperation operation, String suffix, JsonNode contract) {
        assertParameters(spec, operation, suffix, contract.path("parameters"));

        String requestSchema = switch (operation) {
            case CREATE_SESSION -> "CreateSessionRequest";
            case ASK_QUESTION -> "AskQuestionRequest";
            case SAVE_SETTINGS -> "SaveSettingsRequest";
            default -> null;
        };
        JsonNode request = contract.path("requestBody");
        if (requestSchema == null) {
            assertThat(request.isMissingNode()).isTrue();
        } else {
            assertThat(request.path("required").asBoolean()).isTrue();
            assertSchemaReference(spec, jsonSchema(request), requestSchema);
        }

        String dataSchema = switch (operation) {
            case LIST_SPACES -> "SpacePage";
            case GET_SPACE -> "Space";
            case LIST_SESSIONS -> "SessionPage";
            case CREATE_SESSION -> "Session";
            case LIST_MESSAGES -> "MessagePage";
            case ASK_QUESTION -> "Message";
            case GET_SETTINGS, SAVE_SETTINGS -> "Settings";
        };
        JsonNode upstream = contract.path("x-python-upstream");
        assertThat(upstream.path("method").asText()).isEqualTo(operation.method);
        assertThat(upstream.path("path").asText()).isEqualTo(operation.upstreamPath(KB, SESSION)
                .replace(KB.toString(), "{kbId}").replace(SESSION.toString(), "{sessionId}"));
        assertThat(upstream.path("successStatus").asInt()).isEqualTo(operation.successStatus);
        assertSchemaReference(spec, upstream.path("dataSchema"), dataSchema);

        JsonNode responses = contract.path("responses");
        JsonNode success = responses.path(String.valueOf(operation.successStatus));
        assertThat(success.isObject()).as("success response for %s", operation).isTrue();
        assertNoStore(spec, success, operation + " " + operation.successStatus);
        JsonNode successSchema = jsonSchema(success).path("allOf");
        assertSchemaReference(spec, successSchema.path(0), "SuccessEnvelope");
        assertSchemaReference(spec, successSchema.at("/1/properties/data"), dataSchema);
        assertErrors(spec, operation, responses);
    }

    private static void assertParameters(ObjectNode spec, KbOperation operation, String suffix, JsonNode parameters) {
        var expectedParams = new HashSet<String>();
        if (suffix.contains("{kbId}")) {
            expectedParams.add(PARAMS + "KbId");
        }
        if (suffix.contains("{sessionId}")) {
            expectedParams.add(PARAMS + "SessionId");
        }
        if (operation.paged) {
            expectedParams.add(PARAMS + "Cursor");
            expectedParams.add(PARAMS + "Limit");
        }
        if (operation.idempotentKeyRequired) {
            expectedParams.add(PARAMS + "IdempotencyKey");
        }
        assertThat(parameters.isArray()).as("parameter list for %s", operation).isTrue();
        var refs = new HashSet<String>();
        parameters.forEach(parameter -> refs.add(parameter.path("$ref").textValue()));
        assertThat(parameters.size()).as("parameter count for %s", operation).isEqualTo(expectedParams.size());
        assertThat(refs).as("parameter references for %s", operation).isEqualTo(expectedParams);
        for (JsonNode reference : parameters) {
            String component = reference.path("$ref").textValue().substring(PARAMS.length());
            JsonNode definition = resolveComponent(spec, reference, "parameters", operation.toString());
            assertParameter(component, definition);
        }
    }

    private static void assertParameter(String component, JsonNode definition) {
        JsonNode schema = definition.path("schema");
        switch (component) {
            case "KbId" -> assertUuidParameter(component, definition, "kbId", "path");
            case "SessionId" -> assertUuidParameter(component, definition, "sessionId", "path");
            case "IdempotencyKey" -> {
                assertUuidParameter(component, definition, "Idempotency-Key", "header");
                assertSchemaFields(schema, component, "type", "format");
            }
            case "Cursor" -> {
                assertParameterFields(component, definition, "cursor", "query", false, "string");
                assertInteger(schema, "minLength", 1, component);
                assertInteger(schema, "maxLength", 512, component);
            }
            case "Limit" -> {
                assertParameterFields(component, definition, "limit", "query", false, "integer");
                assertInteger(schema, "minimum", 1, component);
                assertInteger(schema, "maximum", 100, component);
                assertInteger(schema, "default", 20, component);
                assertSchemaFields(schema, component, "type", "minimum", "maximum", "default");
            }
            default -> throw new AssertionError("Unexpected parameter component " + component);
        }
    }

    private static void assertUuidParameter(String component, JsonNode definition, String name, String location) {
        assertParameterFields(component, definition, name, location, true, "string");
        assertThat(definition.at("/schema/format").textValue()).as("%s format", component).isEqualTo("uuid");
    }

    private static void assertParameterFields(String component, JsonNode parameter, String name, String location,
            boolean required, String type) {
        assertThat(parameter.path("name").textValue()).as("%s name", component).isEqualTo(name);
        assertThat(parameter.path("in").textValue()).as("%s location", component).isEqualTo(location);
        assertThat(parameter.path("required")).as("%s required", component).isEqualTo(BooleanNode.valueOf(required));
        assertThat(parameter.at("/schema/type").textValue()).as("%s type", component).isEqualTo(type);
    }

    private static void assertInteger(JsonNode schema, String key, int value, String component) {
        assertThat(schema.path(key)).as("%s %s", component, key).isEqualTo(IntNode.valueOf(value));
    }

    private static void assertSchemaFields(JsonNode schema, String component, String... fields) {
        assertThat(schema.properties()).as("%s schema fields", component)
                .extracting(Map.Entry::getKey).containsExactlyInAnyOrder(fields);
    }

    private static void assertErrors(ObjectNode spec, KbOperation operation, JsonNode responses) {
        var errors = EnumSet.of(BAD_REQUEST, UNAUTHENTICATED, FORBIDDEN, INTERNAL_ERROR,
                UPSTREAM_ERROR, UPSTREAM_UNAVAILABLE, UPSTREAM_TIMEOUT);
        if (operation != KbOperation.LIST_SPACES) {
            errors.add(NOT_FOUND);
        }
        if (operation.paged || !operation.method.equals("GET")) {
            errors.add(PARAM_INVALID);
        }
        if (!operation.method.equals("GET")) {
            errors.addAll(EnumSet.of(SPACE_UNAVAILABLE, CAPACITY_LIMIT));
            if (operation.idempotentKeyRequired) {
                errors.addAll(EnumSet.of(IDEMPOTENCY_CONFLICT, REQUEST_IN_PROGRESS));
            } else {
                errors.add(REVISION_CONFLICT);
            }
        }
        Map<String, Set<String>> byStatus = new HashMap<>();
        var upstreamErrors = EnumSet.copyOf(errors);
        upstreamErrors.removeAll(EnumSet.of(UNAUTHENTICATED, INTERNAL_ERROR));
        assertThat(Arrays.stream(KbFailure.Code.values()).filter(operation::acceptsUpstreamFailure).toList())
                .as("upstream error allowlist for %s", operation).containsExactlyInAnyOrderElementsOf(upstreamErrors);
        errors.forEach(error -> byStatus.computeIfAbsent(String.valueOf(error.status), unused -> new HashSet<>())
                .add(error.name()));
        assertThat(responses.size()).as("response status count for %s", operation).isEqualTo(byStatus.size() + 1);
        byStatus.forEach((status, expectedCodes) -> {
            String context = operation + " " + status;
            JsonNode response = resolveComponent(spec, responses.path(status), "responses", context);
            assertNoStore(spec, response, context);
            if (status.equals("429")) {
                JsonNode retry = assertHeaderReference(spec, response, "Retry-After", "RetryAfter", context);
                assertThat(retry.at("/schema/type").textValue()).as("RetryAfter type").isEqualTo("integer");
                assertInteger(retry.path("schema"), "minimum", 0, "RetryAfter");
            }
            JsonNode schema = jsonSchema(response).path("allOf");
            assertSchemaReference(spec, schema.path(0), "ErrorEnvelope");
            var codes = new HashSet<String>();
            schema.at("/1/properties/code/enum").forEach(code -> codes.add(code.asText()));
            assertThat(codes).as("error codes for %s %s", operation, status).isEqualTo(expectedCodes);
        });
    }

    private static JsonNode jsonSchema(JsonNode node) {
        return node.at("/content/application~1json/schema");
    }

    private static void assertSchemaReference(ObjectNode spec, JsonNode reference, String name) {
        assertThat(reference.path("$ref").textValue()).as("%s schema reference", name).isEqualTo(SCHEMAS + name);
        resolveComponent(spec, reference, "schemas", name);
    }

    private static JsonNode resolveComponent(ObjectNode spec, JsonNode reference, String section, String context) {
        String prefix = "#/components/" + section + "/";
        String ref = reference.path("$ref").textValue();
        assertThat(ref).as("%s %s reference", context, section).startsWith(prefix);
        String name = ref.substring(prefix.length());
        assertThat(name).as("%s component name", ref).matches("[A-Za-z0-9._-]+");
        JsonNode component = spec.path("components").path(section).path(name);
        assertThat(component.isObject() && !component.has("$ref")).as("resolved component %s", ref).isTrue();
        return component;
    }

    private static JsonNode assertHeaderReference(ObjectNode spec, JsonNode response, String header,
            String component, String context) {
        JsonNode reference = response.path("headers").path(header);
        assertThat(reference.path("$ref").textValue()).as("%s reference on %s for %s", component, header, context)
                .isEqualTo("#/components/headers/" + component);
        return resolveComponent(spec, reference, "headers", context);
    }

    private static void assertNoStore(ObjectNode spec, JsonNode response, String context) {
        JsonNode noStore = assertHeaderReference(spec, response, "Cache-Control", "NoStore", context);
        assertThat(noStore.has("name") || noStore.has("in")).as("NoStore response header location").isFalse();
        assertThat(noStore.path("required")).as("NoStore required").isEqualTo(BooleanNode.TRUE);
        assertThat(noStore.at("/schema/type").textValue()).as("NoStore type").isEqualTo("string");
        assertThat(noStore.at("/schema/enum")).as("NoStore enum")
                .isEqualTo(JSON.createArrayNode().add("no-store"));
        assertSchemaFields(noStore.path("schema"), "NoStore", "type", "enum");
    }

    private record Route(String method, String path) {
    }
}
