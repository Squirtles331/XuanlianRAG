package com.industrialai.kb.knowledge.controller;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.stream.Stream;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.OpenApiChecks;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.core.DefaultParameterNameDiscoverer;
import org.springframework.core.annotation.SynthesizingMethodParameter;
import org.springframework.web.bind.annotation.ModelAttribute;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RequestPart;

class KbHandlerBindingTest {

    @ParameterizedTest(name = "{0}")
    @MethodSource("operations")
    void keepsPathVariablesAndRawRequestOnTheirIntendedBindingBoundaries(String operationId,
            Map<String, Boolean> documentedPathVariables) {
        var matches = Stream.of(SessionController.class, SettingsController.class, SpaceController.class)
                .flatMap(type -> Arrays.stream(type.getDeclaredMethods()))
                .filter(method -> method.getName().equals(operationId)).toList();
        assertThat(matches).as("handler for %s", operationId).hasSize(1);
        var method = matches.get(0);
        var nameDiscoverer = new DefaultParameterNameDiscoverer();
        var actualPathVariables = new LinkedHashMap<String, Boolean>();
        int servletRequests = 0;
        for (var reflected : method.getParameters()) {
            var parameter = SynthesizingMethodParameter.forParameter(reflected);
            assertThat(parameter.getParameterAnnotations()).as("binding annotations for %s", reflected)
                    .noneMatch(annotation -> annotation instanceof RequestParam || annotation instanceof RequestBody
                            || annotation instanceof RequestHeader || annotation instanceof RequestPart
                            || annotation instanceof ModelAttribute);
            var path = parameter.getParameterAnnotation(PathVariable.class);
            if (path == null) {
                assertThat(parameter.getParameterType()).isEqualTo(HttpServletRequest.class);
                servletRequests++;
            } else {
                assertThat(parameter.getParameterType()).isEqualTo(String.class);
                parameter.initParameterNameDiscovery(nameDiscoverer);
                String name = path.name().isEmpty() ? parameter.getParameterName() : path.name();
                assertThat(name).as("Spring path parameter name").isNotBlank();
                assertThat(actualPathVariables.put(name, path.required())).as("duplicate binding for %s", name).isNull();
            }
        }
        assertThat(servletRequests).as("raw request parameter count").isEqualTo(1);
        assertThat(actualPathVariables).containsExactlyInAnyOrderEntriesOf(documentedPathVariables);
    }

    private static Stream<Arguments> operations() throws IOException {
        var spec = OpenApiChecks.read();
        return spec.path("paths").properties().stream().filter(path -> !path.getKey().equals("/actuator/health"))
                .flatMap(path -> path.getValue().properties().stream())
                .map(operation -> Arguments.of(operation.getValue().path("operationId").textValue(),
                        documentedPathVariables(spec, operation.getValue())));
    }

    private static Map<String, Boolean> documentedPathVariables(JsonNode spec, JsonNode operation) {
        var variables = new LinkedHashMap<String, Boolean>();
        for (JsonNode parameter : operation.path("parameters")) {
            String reference = parameter.path("$ref").textValue();
            assertThat(reference).startsWith("#/components/parameters/");
            JsonNode definition = spec.at(reference.substring(1));
            assertThat(definition.isObject()).as(reference).isTrue();
            if (definition.path("in").asText().equals("path")) {
                variables.put(definition.path("name").textValue(), definition.path("required").booleanValue());
            }
        }
        return variables;
    }
}
