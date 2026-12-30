package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.List;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

class SwaggerControllerTest {
    private final SwaggerController controller = new SwaggerController();

    @Test
    void servesPackagedResourcesOnlyAtTheFixedUrls() throws IOException {
        for (String url : List.of("/swagger-ui/index.html", "/swagger-ui.html", "/swagger-ui/knowledge.html",
                "/swagger-ui/swagger-ui.css", "/swagger-ui/swagger-ui-bundle.js", "/swagger-ui/docs.css",
                "/swagger-ui/init.js", "/swagger-ui/favicon-32x32.png", "/v3/api-docs")) {
            var response = controller.resource(local(url));
            assertThat(response.getStatusCode().value()).isEqualTo(200);
            assertThat(response.getHeaders().getCacheControl()).isEqualTo("no-store");
            assertThat(response.getHeaders().getFirst("Content-Security-Policy")).contains("connect-src 'self'");
            assertThat(response.getBody().contentLength()).isPositive();
        }
        String init = controller.resource(local("/swagger-ui/init.js")).getBody()
                .getContentAsString(StandardCharsets.UTF_8);
        assertThat(init).contains("validatorUrl: null", "persistAuthorization: false", "queryConfigEnabled: false")
                .doesNotContain("localStorage", "sessionStorage", "http://", "https://");
        assertThat(controller.resource(local("/swagger-ui/swagger-initializer.js")).getStatusCode().value()).isEqualTo(404);
    }

    @Test
    void rejectsForeignRequestsAndDocumentOverrides() {
        var request = local("/v3/api-docs");
        request.addHeader("Origin", "http://example.invalid");
        assertThat(controller.resource(request).getStatusCode().value()).isEqualTo(403);
        request = local("/swagger-ui/index.html");
        request.setQueryString("url=/elsewhere");
        assertThat(controller.resource(request).getStatusCode().value()).isEqualTo(403);
        request = local("/swagger-ui/swagger-ui-bundle.js");
        request.addHeader("Sec-Fetch-Site", "cross-site");
        assertThat(controller.resource(request).getStatusCode().value()).isEqualTo(403);
    }

    @Test
    void distinguishesAccountAndCredentialModesAndRequiresVersionOnWrites() throws IOException {
        var spec = new ObjectMapper().readTree(controller.resource(local("/v3/api-docs")).getBody().getContentAsByteArray());
        assertThat(spec.path("openapi").textValue()).isEqualTo("3.0.3");
        var paths = spec.path("paths");
        assertThat(paths.size()).isGreaterThanOrEqualTo(60);
        assertThat(paths.path("/api/v1/system/captcha").at("/get/security").isEmpty()).isTrue();
        var login = paths.path("/api/v1/system/login").get("post");
        var examples = login.at("/requestBody/content/application~1json/examples");
        assertThat(examples.at("/platform/value/tenantId").textValue()).isEmpty();
        assertThat(examples.at("/tenant/value/tenantId").textValue()).isNotBlank();
        assertThat(examples.at("/credential/value").isObject()).isTrue();
        assertThat(login.at("/responses/422/description").textValue()).contains("CAPTCHA_REQUIRED", "PASSWORD_EXPIRED");
        assertThat(spec.at("/components/schemas/Snapshot/properties/account/properties/username/type").textValue())
                .isEqualTo("string");
        assertThat(paths.path("/api/v1/system/refresh").at("/post/security/1/Refresh").isArray()).isTrue();
        assertThat(paths.path("/api/v1/system/refresh").at("/post/security").toString()).doesNotContain("Session");
        for (String header : List.of("X-System-Session", "X-System-Refresh")) {
            assertThat(login.at("/responses/200/headers").has(header)).isTrue();
            assertThat(paths.path("/api/v1/system/refresh").at("/post/responses/200/headers").has(header)).isTrue();
        }
        assertThat(paths.path("/api/v1/system/tenants/{id}").at("/put/parameters/1/name").textValue()).isEqualTo("If-Match");
        var ids = new HashSet<String>();
        for (JsonNode methods : paths) {
            for (JsonNode operation : methods) {
                assertThat(ids.add(operation.get("operationId").textValue())).isTrue();
                assertThat(operation.at("/responses/200/content/application~1json/schema").isObject()).isTrue();
            }
        }
        for (JsonNode ref : spec.findValues("$ref")) {
            assertThat(ref.textValue()).startsWith("#/");
            assertThat(spec.at(ref.textValue().substring(1)).isMissingNode()).isFalse();
        }
        assertThat(spec.toString()).doesNotContain("secretDigest", "hashes", "delegation", "salt");
    }

    private static MockHttpServletRequest local(String url) {
        var request = new MockHttpServletRequest("GET", url);
        request.setLocalPort(18240);
        request.addHeader("Host", "127.0.0.1:18240");
        return request;
    }
}
