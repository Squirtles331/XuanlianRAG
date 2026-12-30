package com.industrialai.kb.system;

import java.nio.charset.StandardCharsets;
import java.util.Map;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.Resource;
import org.springframework.http.CacheControl;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 同源的本机开发文档。只发布固定的两份接口说明和 Swagger UI 运行资源。
 * 禁止通过请求参数切换文档来源，也不开放通用 WebJar 目录和默认演示页面。
 */
@RestController
@Profile("dev & !prod & !production")
@ConditionalOnProperty(name = {"KB_SYSTEM_ADMIN", "KB_DEV_ENABLED"})
final class SwaggerController {
    private static final String WEBJAR = "META-INF/resources/webjars/swagger-ui/5.36.0/";
    private static final String DOCS = "/v3/api-docs";
    private static final String KNOWLEDGE = DOCS + "/knowledge.yaml";
    private static final String SHORT = "/swagger-ui.html";
    private static final String HOME = "/swagger-ui/index.html";
    private static final String KB = "/swagger-ui/knowledge.html";
    private static final String INIT = "/swagger-ui/init.js";
    private static final String STYLE = "/swagger-ui/docs.css";
    private static final String BUNDLE = "/swagger-ui/swagger-ui-bundle.js";
    private static final String CSS = "/swagger-ui/swagger-ui.css";
    private static final String ICON = "/swagger-ui/favicon-32x32.png";
    private static final String LICENSE = "/swagger-ui/swagger-ui-bundle.js.LICENSE.txt";
    private static final String POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; "
            + "style-src-attr 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
            + "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'";
    private static final Map<String, String> FILES = Map.of(
            SHORT, "swagger/index.html", HOME, "swagger/index.html", KB, "swagger/index.html",
            INIT, "swagger/init.js", STYLE, "swagger/docs.css",
            BUNDLE, WEBJAR + "swagger-ui-bundle.js", CSS, WEBJAR + "swagger-ui.css",
            ICON, WEBJAR + "favicon-32x32.png", LICENSE, WEBJAR + "swagger-ui-bundle.js.LICENSE.txt",
            KNOWLEDGE, "openapi.yaml");
    private final Resource document = new ByteArrayResource(SystemOpenApi.describe().toString()
            .getBytes(StandardCharsets.UTF_8));

    @GetMapping({SHORT, HOME, KB, INIT, STYLE, BUNDLE, CSS, ICON, LICENSE, DOCS, KNOWLEDGE})
    ResponseEntity<Resource> resource(HttpServletRequest request) {
        if (!SystemController.sameOrigin(request) || request.getQueryString() != null) {
            return ResponseEntity.status(403).build();
        }
        String path = request.getRequestURI();
        if (!DOCS.equals(path) && !FILES.containsKey(path)) {
            return ResponseEntity.notFound().build();
        }
        Resource file = DOCS.equals(path) ? document : new ClassPathResource(FILES.get(path));
        if (!file.exists()) {
            return ResponseEntity.notFound().build();
        }
        String type = switch (path) {
            case DOCS -> "application/json";
            case KNOWLEDGE -> "application/yaml;charset=UTF-8";
            case BUNDLE, INIT -> "text/javascript;charset=UTF-8";
            case STYLE, CSS -> "text/css;charset=UTF-8";
            case ICON -> "image/png";
            case LICENSE -> "text/plain;charset=UTF-8";
            default -> "text/html;charset=UTF-8";
        };
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .header("Content-Security-Policy", POLICY)
                .header("Referrer-Policy", "no-referrer")
                .header("X-Content-Type-Options", "nosniff")
                .contentType(MediaType.parseMediaType(type))
                .body(file);
    }
}
