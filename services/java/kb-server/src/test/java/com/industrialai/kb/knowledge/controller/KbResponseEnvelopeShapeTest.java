package com.industrialai.kb.knowledge.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;

import java.io.IOException;
import java.lang.reflect.Method;
import java.lang.reflect.ParameterizedType;
import java.lang.reflect.RecordComponent;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;

import com.industrialai.kb.OpenApiChecks;
import java.util.stream.Stream;
import com.industrialai.kb.common.model.resp.Envelope;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.core.annotation.AnnotatedElementUtils;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;

/**
 * 防止业务响应在泛型擦除后丢失封装约束。
 *
 * <p>以打包的 OpenAPI 定位八个业务方法，按名称和类型核对组件，不约束 JSON 字段顺序。
 * <p>仅检查声明，不启动服务，不覆盖健康探针或运行时序列化。
 */
class KbResponseEnvelopeShapeTest {

    @ParameterizedTest(name = "{0}")
    @MethodSource("operations")
    void returnsDocumentedEnvelope(Operation operation) {
        var matches = Stream.of(SessionController.class, SettingsController.class, SpaceController.class)
                .flatMap(type -> Arrays.stream(type.getDeclaredMethods()))
                .filter(method -> method.getName().equals(operation.id())).toList();
        assertThat(matches).as("handler for %s", operation).hasSize(1);
        Method handler = matches.get(0);
        var root = AnnotatedElementUtils.findMergedAnnotation(handler.getDeclaringClass(), RequestMapping.class);
        var route = AnnotatedElementUtils.findMergedAnnotation(handler, RequestMapping.class);
        assertThat(root).isNotNull();
        assertThat(route).as("mapping for %s", handler).isNotNull();
        assertThat(route.method()).containsExactly(operation.method());
        assertThat(root.path()).hasSize(1);
        assertThat(route.path()).hasSizeLessThanOrEqualTo(1);
        String suffix = route.path().length == 0 ? "" : route.path()[0];
        assertThat(root.path()[0] + suffix).isEqualTo(operation.path());

        assertResponseType(handler);
        assertEnvelopeFields(Envelope.class);
    }

    private static List<Operation> operations() throws IOException {
        var operations = OpenApiChecks.read().path("paths").properties().stream()
                .filter(path -> !path.getKey().equals("/actuator/health"))
                .flatMap(path -> path.getValue().properties().stream().map(entry -> new Operation(
                        entry.getValue().path("operationId").textValue(),
                        RequestMethod.valueOf(entry.getKey().toUpperCase(Locale.ROOT)), path.getKey())))
                .toList();
        assertThat(operations).extracting(Operation::id).containsExactlyInAnyOrder(
                "listSpaces", "getSpace", "listSessions", "createSession",
                "listMessages", "askQuestion", "getSettings", "saveSettings");
        return operations;
    }

    private static void assertResponseType(Method handler) {
        var type = assertInstanceOf(ParameterizedType.class, handler.getGenericReturnType(),
                "parameterized response for " + handler);
        assertThat(type.getRawType()).isEqualTo(ResponseEntity.class);
        assertThat(type.getActualTypeArguments()).as("response body for %s", handler)
                .containsExactly(Envelope.class);
    }

    private static void assertEnvelopeFields(Class<?> envelope) {
        assertThat(envelope.isRecord()).as("record %s", envelope).isTrue();
        var fields = Arrays.stream(envelope.getRecordComponents())
                .collect(Collectors.toMap(RecordComponent::getName, RecordComponent::getGenericType));
        assertThat(fields).as("envelope fields").isEqualTo(Map.of(
                "code", String.class, "message", String.class, "data", Object.class, "traceId", UUID.class));
    }

    @Test
    void rejectsRawResponse() throws NoSuchMethodException {
        Method raw = InvalidHandlers.class.getDeclaredMethod("raw");
        assertThatThrownBy(() -> assertResponseType(raw))
                .isInstanceOf(AssertionError.class).hasMessageContaining("parameterized response");
    }

    @Test
    void rejectsDifferentBodyType() throws NoSuchMethodException {
        Method wrongBody = InvalidHandlers.class.getDeclaredMethod("wrongBody");
        assertThatThrownBy(() -> assertResponseType(wrongBody))
                .isInstanceOf(AssertionError.class).hasMessageContaining("response body");
    }

    @Test
    void rejectsMissingTraceId() {
        record MissingTraceId(String code, String message, Object data) {}
        assertThatThrownBy(() -> assertEnvelopeFields(MissingTraceId.class))
                .isInstanceOf(AssertionError.class).hasMessageContaining("traceId");
    }

    @Test
    void rejectsStringTraceId() {
        record StringTraceId(String code, String message, Object data, String traceId) {}
        assertThatThrownBy(() -> assertEnvelopeFields(StringTraceId.class))
                .isInstanceOf(AssertionError.class).hasMessageContaining("traceId");
    }

    private interface InvalidHandlers {
        @SuppressWarnings("rawtypes")
        ResponseEntity raw();

        ResponseEntity<Object> wrongBody();
    }

    private record Operation(String id, RequestMethod method, String path) {}
}
