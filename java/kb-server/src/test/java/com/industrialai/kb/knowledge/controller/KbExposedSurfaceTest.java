package com.industrialai.kb.knowledge.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.industrialai.kb.OpenApiChecks;
import com.industrialai.kb.knowledge.client.PythonClient;
import com.industrialai.kb.support.RegistryFixture;
import jakarta.servlet.DispatcherType;
import jakarta.servlet.RequestDispatcher;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.actuate.endpoint.web.WebEndpointsSupplier;
import org.springframework.boot.actuate.endpoint.web.servlet.WebMvcEndpointHandlerMapping;
import org.springframework.boot.autoconfigure.web.servlet.error.BasicErrorController;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

/** 验证实际开发态 Servlet 装配，拦截唯一的上游调用边界。 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.MOCK,
        useMainMethod = SpringBootTest.UseMainMethod.ALWAYS)
@ActiveProfiles("dev")
@AutoConfigureMockMvc
class KbExposedSurfaceTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final String BUSINESS_ROOT = "/api/v1/kb/knowledge-spaces";
    private static final String HEALTH = "/actuator/health";
    private static final String PRIVATE_MARKER = "synthetic-surface-internal-detail";
    private static Path registry;

    @Autowired
    @Qualifier("requestMappingHandlerMapping")
    private RequestMappingHandlerMapping mvcMappings;

    @Autowired
    private WebMvcEndpointHandlerMapping actuatorMappings;

    @Autowired
    private WebEndpointsSupplier webEndpoints;

    @Autowired
    private MockMvc mvc;

    @MockitoBean(enforceOverride = true)
    private PythonClient python;

    @DynamicPropertySource
    static void localRegistry(DynamicPropertyRegistry properties) throws IOException {
        Path directory = RegistryFixture.privateDirectory(Path.of("target").toAbsolutePath(),
                "kb-surface-private-" + UUID.randomUUID());
        registry = directory.resolve("registry.json");
        Instant now = Instant.now();
        JSON.writeValue(registry.toFile(), Map.of("users", List.of(user(now), user(now))));
        properties.add("KB_JAVA_RUNTIME_DIR", directory::toString);
        properties.add("KB_JAVA_REGISTRY_FILE", registry::toString);
        properties.add("KB_DEV_ENABLED", () -> "true");
    }

    @AfterAll
    static void removeRegistry() throws IOException {
        if (registry != null) {
            Files.deleteIfExists(registry);
            Files.delete(registry.getParent());
        }
    }

    @AfterEach
    void doesNotCallPython() {
        verifyNoInteractions(python);
    }

    @Test
    void registersOnlyDocumentedBusinessOperationsAndFrameworkErrorHandler() throws IOException {
        OpenApiChecks.assertMatches(OpenApiChecks.read(), mvcMappings);
        mvcMappings.getHandlerMethods().forEach((mapping, handler) -> {
            if (handler.getBeanType() == BasicErrorController.class) {
                assertThat(mapping.getPatternValues()).containsExactly("/error");
            } else {
                assertThat(handler.getBeanType()).isIn(SessionController.class, SettingsController.class, SpaceController.class);
                assertThat(mapping.getPatternValues()).allSatisfy(path ->
                        assertThat(path).startsWith(BUSINESS_ROOT));
            }
        });
    }

    @Test
    void exposesOnlyMinimalHealthWithoutDiscoveryOrDebugRoutes() throws Exception {
        assertThat(webEndpoints.getEndpoints()).extracting(endpoint -> endpoint.getEndpointId().toString())
                .containsExactly("health");
        var paths = actuatorMappings.getHandlerMethods().keySet().stream()
                .flatMap(mapping -> mapping.getPatternValues().stream()).toList();
        assertThat(paths).containsExactlyInAnyOrder(HEALTH, HEALTH + "/**");
        mvc.perform(get(HEALTH + "?showDetails=always"))
                .andExpect(status().isOk()).andExpect(content().string("{\"status\":\"UP\"}"));
        for (String path : List.of("/actuator", "/actuator/env", "/actuator/configprops", "/actuator/beans",
                "/actuator/mappings", "/actuator/health/liveness", "/actuator/health/readiness",
                "/v3/api-docs", "/swagger-ui/index.html", "/doc.html", "/api/v1/kb/debug",
                "/system/", "/system/console.js", "/system/console.css", "/api/v1/system",
                "/admin/", "/admin/assets/index.js", "/admin/pdf.mjs", "/admin/pdf.worker.mjs",
                "/system/pdf.mjs", "/system/pdf.worker.mjs",
                "/swagger-ui.html", "/v3/api-docs/knowledge.yaml", "/webjars/pdfjs-dist/6.5.438/build/pdf.min.mjs")) {
            mvc.perform(get(path)).andExpect(status().isNotFound()).andExpect(content().string(""));
        }
        mvc.perform(patch(BUSINESS_ROOT)).andExpect(status().isMethodNotAllowed()).andExpect(content().string(""));
    }

    @Test
    void hidesInternalDetailsOnRealSpringErrorDispatch() throws Exception {
        var response = mvc.perform(get("/error").accept(MediaType.APPLICATION_JSON)
                .param("trace", "true").param("message", "true").param("errors", "true")
                .requestAttr(RequestDispatcher.ERROR_STATUS_CODE, 500)
                .requestAttr(RequestDispatcher.ERROR_REQUEST_URI, "/api/v1/kb/debug")
                .requestAttr(RequestDispatcher.ERROR_MESSAGE, PRIVATE_MARKER)
                .requestAttr(RequestDispatcher.ERROR_EXCEPTION, new IllegalStateException(PRIVATE_MARKER))
                .with(request -> {
                    request.setDispatcherType(DispatcherType.ERROR);
                    return request;
                })).andExpect(status().isInternalServerError()).andReturn().getResponse();
        var body = JSON.readTree(response.getContentAsByteArray());
        assertThat(body.properties()).extracting(Map.Entry::getKey)
                .containsExactlyInAnyOrder("timestamp", "status", "error", "path");
        assertThat(body.path("status").asInt()).isEqualTo(500);
        assertThat(body.path("error").asText()).isEqualTo("Internal Server Error");
        assertThat(response.getContentAsString()).doesNotContain(PRIVATE_MARKER, "IllegalStateException");
    }

    private static Map<String, ?> user(Instant now) {
        return Map.of("subject", UUID.randomUUID(), "browser", credential("kb-bff", now),
                "delegation", credential("kb-python", now));
    }

    private static Map<String, ?> credential(String audience, Instant now) {
        return Map.of("token", UUID.randomUUID().toString().replace("-", ""), "audience", audience,
                "active", true, "purpose", "kb-local-development", "notBefore", now.minusSeconds(60).toString(),
                "expiresAt", now.plusSeconds(1800).toString());
    }
}
