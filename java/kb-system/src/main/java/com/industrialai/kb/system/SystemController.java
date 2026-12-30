package com.industrialai.kb.system;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.exception.AccessFailure;
import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemPolicy.View;
import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.CacheControl;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

/**
 * Java 同源管理入口。三个固定静态资源不包含业务数据，所有数据请求每次都重新认证。
 * 本模块既不调用 Python，也不会从管理角色推导知识库授权。
 */
@RestController
@Profile("dev & !prod & !production")
@ConditionalOnProperty(name = {"KB_SYSTEM_ADMIN", "KB_DEV_ENABLED"})
final class SystemController {

    private static final Logger LOG = LoggerFactory.getLogger(SystemController.class);
    private static final String API = "/api/v1/system";
    private static final Pattern REVISION = Pattern.compile("\"[1-9][0-9]{0,9}\"");
    private static final Set<String> RESERVED = Set.of(
            "X-KB-Expected-Subject", "X-User", "X-User-Id", "X-Tenant", "X-Tenant-Id",
            "X-Role", "X-Roles", "X-Forwarded-User", "X-Remote-User", "X-Proxy-User");

    private final DevAccess access;
    private final SystemService service;

    SystemController(DevAccess access, SystemService service) {
        this.access = access;
        this.service = service;
    }

    @GetMapping({"/system/", "/system/console.css", "/system/console.js"})
    ResponseEntity<ClassPathResource> asset(HttpServletRequest request) {
        if (!sameOrigin(request) || request.getQueryString() != null) {
            return ResponseEntity.status(403).build();
        }
        String path = request.getRequestURI();
        String type = switch (path) {
            case "/system/" -> "text/html";
            case "/system/console.css" -> "text/css";
            case "/system/console.js" -> "text/javascript";
            default -> null;
        };
        if (type == null) {
            return ResponseEntity.notFound().build();
        }
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                        + "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'none'; "
                        + "base-uri 'none'")
                .header("X-Content-Type-Options", "nosniff")
                .header("Referrer-Policy", "no-referrer")
                .contentType(MediaType.parseMediaType(type + ";charset=UTF-8"))
                .body(new ClassPathResource(path.equals("/system/") ? "/system/console.html" : path));
    }

    @GetMapping(API)
    ResponseEntity<Envelope> snapshot(HttpServletRequest request) {
        return execute(request, null, null);
    }

    @GetMapping(API + "/dictionaries/{id}/options")
    ResponseEntity<Envelope> options(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "dictionaries", id);
    }

    @RequestMapping(value = {API + "/{section}", API + "/{section}/{id}"},
            method = {RequestMethod.POST, RequestMethod.PUT, RequestMethod.DELETE})
    ResponseEntity<Envelope> mutate(HttpServletRequest request, @PathVariable String section,
            @PathVariable(required = false) String id) {
        return execute(request, section, id);
    }

    private ResponseEntity<Envelope> execute(HttpServletRequest request, String section, String id) {
        UUID trace = UUID.randomUUID();
        int status;
        Envelope result;
        try {
            if (!sameOrigin(request)) {
                throw SystemFailure.denied();
            }
            String method = request.getMethod();
            boolean options = method.equals("GET") && section != null;
            String path = API + (section == null ? "" : "/" + section) + (id == null ? "" : "/" + id);
            if (request.getQueryString() != null || request.getHeader("Content-Encoding") != null
                    || !request.getRequestURI().equals(options ? path + "/options" : path)
                    || Collections.list(request.getHeaderNames()).stream()
                            .anyMatch(key -> RESERVED.stream().anyMatch(key::equalsIgnoreCase))) {
                throw badRequest();
            }
            JsonNode input = body(request, method);
            UUID subject = access.authenticate(headers(request, "Authorization")).subject();
            Object data;
            if (section == null) {
                data = service.read(subject);
            } else if (options) {
                data = service.options(subject, id);
            } else {
                data = service.change(subject, revision(request), method, section, id, input);
            }
            result = new Envelope("OK", "", data, trace);
            status = 200;
        } catch (SystemFailure failure) {
            status = failure.status;
            result = new Envelope(failure.code, failure.getMessage(), null, trace);
        } catch (AccessFailure failure) {
            boolean unavailable = failure.reason() == AccessFailure.Reason.UNAVAILABLE;
            status = unavailable ? 503 : 401;
            result = new Envelope(unavailable ? "UNAVAILABLE" : "UNAUTHENTICATED",
                    unavailable ? "本机身份登记暂不可用" : "请检查登录凭据或重新登录", null, trace);
        } catch (RuntimeException failure) {
            status = 503;
            result = new Envelope("UNAVAILABLE", "系统管理暂不可用，请检查本机存储", null, trace);
        }
        // 只记录固定操作与结果。路径中的主体、原始请求头、正文和异常不进入日志。
        String resource = section == null ? "snapshot" : SystemState.SECTIONS.contains(section) ? section : "unknown";
        LOG.info("system method={} resource={} decision={} traceId={}", request.getMethod(), resource, result.code(), trace);
        var response = ResponseEntity.status(status).cacheControl(CacheControl.noStore())
                .header("X-Content-Type-Options", "nosniff");
        if (result.data() instanceof View view) {
            response.eTag("\"" + view.revision() + "\"");
        }
        return response.body(result);
    }

    private static List<String> headers(HttpServletRequest request, String name) {
        return Collections.list(request.getHeaders(name));
    }

    private static boolean sameOrigin(HttpServletRequest request) {
        String host = "127.0.0.1" + (request.getLocalPort() == 80 ? "" : ":" + request.getLocalPort());
        List<String> origins = headers(request, "Origin");
        return headers(request, "Host").equals(List.of(host))
                && (origins.isEmpty() || origins.equals(List.of("http://" + host)))
                && headers(request, "Sec-Fetch-Site").stream()
                        .allMatch(site -> site.equals("none") || site.equals("same-origin"));
    }

    private static int revision(HttpServletRequest request) {
        List<String> values = headers(request, "If-Match");
        if (values.isEmpty()) {
            throw new SystemFailure(428, "REVISION_REQUIRED", "请先读取当前版本");
        }
        if (values.size() == 1 && REVISION.matcher(values.get(0)).matches()) {
            String raw = values.get(0);
            try {
                return Integer.parseInt(raw.substring(1, raw.length() - 1));
            } catch (NumberFormatException outOfRange) {
                throw badRequest();
            }
        }
        throw badRequest();
    }

    private static JsonNode body(HttpServletRequest request, String method) {
        if (method.equals("GET") || method.equals("DELETE")) {
            if (request.getContentLengthLong() > 0 || request.getHeader("Transfer-Encoding") != null) {
                throw badRequest();
            }
            return null;
        }
        if (!(method.equals("POST") || method.equals("PUT")) || headers(request, "Content-Type").size() != 1) {
            throw badRequest();
        }
        try {
            MediaType type = MediaType.parseMediaType(request.getContentType());
            if (!MediaType.APPLICATION_JSON.equalsTypeAndSubtype(type)
                    || type.getCharset() != null && !StandardCharsets.UTF_8.equals(type.getCharset())) {
                throw badRequest();
            }
            JsonNode input = ProtocolJson.read(request.getInputStream(), 65_536);
            if (!input.isObject()) {
                throw badRequest();
            }
            return input;
        } catch (IOException | IllegalArgumentException invalid) {
            throw badRequest();
        }
    }

    private static SystemFailure badRequest() {
        return new SystemFailure(400, "BAD_REQUEST", "请求格式无效");
    }
}
