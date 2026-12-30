package com.industrialai.kb.system;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonUnwrapped;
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
 * Java 同源管理入口。固定静态资源不包含业务数据，所有数据请求每次都重新认证。
 * 本模块既不调用 Python，也不会从管理角色推导知识库授权。
 */
@RestController
@Profile("dev & !prod & !production")
@ConditionalOnProperty(name = {"KB_SYSTEM_ADMIN", "KB_DEV_ENABLED"})
final class SystemController {

    private static final Logger LOG = LoggerFactory.getLogger(SystemController.class);
    private static final String SESSION = "X-System-Session";
    private static final String REFRESH = "X-System-Refresh";
    private static final String APP_KEY = "X-App-Key";
    private static final String APP_SECRET = "X-App-Secret";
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

    private static final String PDF_BUILD = "/META-INF/resources/webjars/pdfjs-dist/6.5.438/build/";
    private static final Map<String, String> PDF_MODULES = Map.of(
            "/system/pdf.mjs", PDF_BUILD + "pdf.min.mjs",
            "/system/pdf.worker.mjs", PDF_BUILD + "pdf.worker.min.mjs");

    @GetMapping({"/system/", "/system/pdf.mjs", "/system/pdf.worker.mjs", "/system/console.css", "/system/console.js",
            "/system/applications.js", "/system/applications.css", "/system/tasks.js", "/system/tasks.css",
            "/system/generator.js", "/system/generator.css", "/system/tenancy.js", "/system/tenancy.css",
            "/system/channels.js", "/system/channels.css", "/system/clients.js", "/system/clients.css",
            "/system/analytics.js", "/system/analytics.css", "/system/sms-logs.js", "/system/sms-logs.css",
            "/system/access.js", "/system/access.css", "/system/object-store.js", "/system/object-store.css",
            "/system/notices.js", "/system/notices.css", "/system/files.js", "/system/files.css",
            "/system/monitor.js", "/system/monitor.css", "/system/workbench.js", "/system/workbench.css"})
    ResponseEntity<ClassPathResource> asset(HttpServletRequest request) {
        if (!sameOrigin(request) || request.getQueryString() != null) {
            return ResponseEntity.status(403).build();
        }
        String path = request.getRequestURI();
        boolean pdf = PDF_MODULES.containsKey(path);
        if (!pdf && !path.equals("/system/") && !path.matches(
                "/system/(console|notices|files|monitor|workbench|applications|tasks|generator|tenancy|channels|clients|analytics|sms-logs|access|object-store)\\.(js|css)")) {
            return ResponseEntity.notFound().build();
        }
        return staticFile(path.equals("/system/") ? "/system/console.html" : PDF_MODULES.getOrDefault(path, path));
    }

    @GetMapping({"/admin/", "/admin/assets/{file}"})
    ResponseEntity<ClassPathResource> adminAsset(HttpServletRequest request) {
        if (!sameOrigin(request) || request.getQueryString() != null) {
            return ResponseEntity.status(403).build();
        }
        String path = request.getRequestURI();
        if (path.equals("/admin/")) {
            return staticFile("/admin-ui/index.html");
        }
        if (!path.matches("/admin/assets/[a-zA-Z0-9_-]+\\.(js|css)")) {
            return ResponseEntity.notFound().build();
        }
        return staticFile("/admin-ui/" + path.substring("/admin/".length()));
    }

    private static ResponseEntity<ClassPathResource> staticFile(String path) {
        var resource = new ClassPathResource(path);
        if (!resource.exists()) {
            return ResponseEntity.notFound().build();
        }
        boolean pdf = PDF_MODULES.containsValue(path);
        String type = path.endsWith(".css") ? "text/css" : pdf || path.endsWith(".js") ? "text/javascript" : "text/html";
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .header("Content-Security-Policy", pdf ? "default-src 'none'; connect-src 'none'; frame-ancestors 'none'"
                        : "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self'; "
                        + "connect-src 'self'; img-src 'self' data: blob:; media-src blob:; frame-ancestors 'none'; form-action 'none'; "
                        + "base-uri 'none'")
                .header("X-Content-Type-Options", "nosniff")
                .header("Referrer-Policy", "no-referrer")
                .contentType(MediaType.parseMediaType(type + ";charset=UTF-8"))
                .body(resource);
    }

    @GetMapping(API)
    ResponseEntity<Envelope> snapshot(HttpServletRequest request) {
        return execute(request, "snapshot", null);
    }

    @GetMapping(API + "/uploads/{id}")
    ResponseEntity<Envelope> uploadProgress(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "uploads", id);
    }

    @GetMapping(API + "/captcha")
    ResponseEntity<Envelope> captcha(HttpServletRequest request) {
        return execute(request, "captcha", null);
    }

    @GetMapping(API + "/dictionaries/{id}/options")
    ResponseEntity<Envelope> options(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "options", id);
    }

    @GetMapping(API + "/files/{id}/content")
    ResponseEntity<Envelope> download(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "files", id);
    }

    @GetMapping(API + "/generator/{id}/preview")
    ResponseEntity<Envelope> preview(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "preview", id);
    }

    @GetMapping(API + "/generator/{id}/archive")
    ResponseEntity<Envelope> archive(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "archive", id);
    }

    @GetMapping(API + "/open/status")
    ResponseEntity<Envelope> appStatus(HttpServletRequest request) {
        return execute(request, "open", null);
    }

    @GetMapping(API + "/open/dictionaries/{id}/options")
    ResponseEntity<Envelope> appOptions(HttpServletRequest request, @PathVariable String id) {
        return execute(request, "open", id);
    }

    @RequestMapping(value = {API + "/{section}", API + "/{section}/{id}"},
            method = {RequestMethod.POST, RequestMethod.PUT, RequestMethod.DELETE})
    ResponseEntity<Envelope> mutate(HttpServletRequest request, @PathVariable String section,
            @PathVariable(required = false) String id) {
        return execute(request, section, id);
    }

    /** 运行期会话信息独立于持久化快照。普通账号不接收其他主体的在线状态或操作记录。 */
    private record Snapshot(@JsonUnwrapped View view, SessionMonitor.View monitor,
            @JsonInclude(JsonInclude.Include.NON_NULL) ApplicationCenter.Issued issued) {
        @Override
        public String toString() {
            return "Snapshot[redacted]";
        }
    }

    private ResponseEntity<Envelope> execute(HttpServletRequest request, String section, String id) {
        UUID trace = UUID.randomUUID();
        long started = System.nanoTime();
        String method = request.getMethod();
        boolean login = method.equals("POST") && "login".equals(section) && id == null;
        boolean refreshing = method.equals("POST") && "refresh".equals(section) && id == null;
        String resource = SystemChanges.known(section) || Set.of("snapshot", "login", "logout", "online", "options",
                "preview", "archive", "open", "uploads", "refresh")
                .contains(section) ? section : "unknown";
        UUID subject = null;
        SessionMonitor monitor = service.monitor();
        int status;
        Envelope result;
        SessionMonitor.Tokens issued = null;
        try {
            validateRequest(request, method, section, id);
            JsonNode input = body(request, method);
            List<String> sessions = headers(request, SESSION);
            List<String> refreshHeaders = headers(request, REFRESH);
            if (refreshing ? !sessions.isEmpty() || refreshHeaders.size() != 1 || !input.isEmpty()
                    : !refreshHeaders.isEmpty()) {
                throw badRequest();
            }
            if ("GET".equals(method) && "captcha".equals(section)) {
                if (!sessions.isEmpty() || request.getHeader("Authorization") != null
                        || request.getHeader(APP_KEY) != null || request.getHeader(APP_SECRET) != null) {
                    throw badRequest();
                }
                return ResponseEntity.ok().cacheControl(CacheControl.noStore()).header("X-Content-Type-Options", "nosniff")
                        .body(new Envelope("OK", "", service.captcha(), trace));
            }
            if ("GET".equals(method) && "open".equals(section)) {
                // 只读应用凭据与管理台会话是两条独立入口，不接受混合身份。
                if (!sessions.isEmpty() || request.getHeader("Authorization") != null) {
                    throw badRequest();
                }
                String key = singleAppHeader(request, APP_KEY);
                synchronized (service) {
                    Object data = service.open(key, singleAppHeader(request, APP_SECRET), id);
                    monitor = service.applicationMonitor(key);
                    result = new Envelope("OK", "", data, trace);
                }
            } else {
                if (request.getHeader(APP_KEY) != null || request.getHeader(APP_SECRET) != null
                        || login && !sessions.isEmpty()) {
                    throw badRequest();
                }
                if (login) {
                    service.monitor().beforeLogin();
                }
                var identity = access.systemIdentity(headers(request, "Authorization"));
                subject = identity.subject();
                // 读取网络数据和登记均在锁外。会话、权限校验与变更在同一临界区，
                // 保证管理员撤权成功后，排队的旧会话不能再读写。
                synchronized (service) {
                    monitor = service.monitor(subject);
                    if (!service.accessible(subject)) {
                        monitor.revoke(subject.toString());
                        throw SystemFailure.denied();
                    }
                    String secret;
                    Object data;
                    if (!login) {
                        service.checkPasswordExpiry(subject);
                    }
                    if (refreshing) {
                        data = service.read(subject);
                        issued = monitor.refresh(subject.toString(), identity.client(), refreshHeaders.get(0));
                        secret = issued.access();
                    } else if (login) {
                        // 核验登记期间其他请求可能触发全局锁定。发放租户会话时也要重新检查。
                        SessionMonitor platform = service.monitor();
                        platform.beforeLogin();
                        View current = service.authenticate(subject, identity.client(), input);
                        issued = monitor.issue(subject.toString(), current.displayName(), identity.client());
                        if (monitor != platform) {
                            platform.loginSucceeded();
                        }
                        secret = issued.access();
                        data = current;
                    } else {
                        secret = sessions.size() == 1 ? sessions.get(0) : null;
                        monitor.require(subject.toString(), secret, identity.client());
                        data = dispatch(request, subject, secret, section, id, input);
                    }
                    if (data instanceof SystemService.Change change) {
                        // 修改密码会撤销本人的所有会话，普通用户也只能收到写入回执。
                        data = "password".equals(section) ? Map.of("revision", change.view().revision(), "signedOut", true)
                                : snapshotAfterRequest(monitor, change.view(), secret, false, change.issued());
                    } else if (data instanceof View view) {
                        data = snapshotAfterRequest(monitor, view, secret, true, null);
                    }
                    result = new Envelope("OK", "", data, trace);
                }
            }
            status = 200;
        } catch (SystemFailure failure) {
            status = failure.status;
            result = new Envelope(failure.code, failure.getMessage(), null, trace);
        } catch (AccessFailure failure) {
            boolean unavailable = failure.reason() == AccessFailure.Reason.UNAVAILABLE;
            if (login && !unavailable) {
                synchronized (service) {
                    service.monitor().loginFailed();
                }
            }
            status = unavailable ? 503 : 401;
            result = new Envelope(unavailable ? "UNAVAILABLE" : "UNAUTHENTICATED",
                    unavailable ? "本机身份登记暂不可用" : "请检查登录凭据或重新登录", null, trace);
        } catch (RuntimeException failure) {
            status = 503;
            result = new Envelope("UNAVAILABLE", "系统管理暂不可用，请检查本机存储", null, trace);
        }
        monitor.track(subject == null ? null : subject.toString(), method, resource, result.code(),
                trace.toString(), (System.nanoTime() - started) / 1_000_000,
                new SessionMonitor.HttpInfo(status, "application/json".equalsIgnoreCase(
                        String.valueOf(request.getContentType()).split(";", 2)[0].trim()),
                        request.getHeader("If-Match") != null, true, true));
        LOG.info("system method={} resource={} decision={} traceId={}", method, resource, result.code(), trace);
        var response = ResponseEntity.status(status).cacheControl(CacheControl.noStore())
                .header("X-Content-Type-Options", "nosniff");
        if (result.data() instanceof Snapshot snapshot) {
            response.eTag("\"" + snapshot.view().revision() + "\"");
            if (issued != null) {
                response.header(SESSION, issued.access()).header(REFRESH, issued.refresh());
            }
        }
        return response.body(result);
    }

    private static String singleAppHeader(HttpServletRequest request, String name) {
        var values = headers(request, name);
        if (values.size() != 1) {
            throw new SystemFailure(401, "UNAUTHENTICATED", "应用凭据无效");
        }
        return values.get(0);
    }

    private Object snapshotAfterRequest(SessionMonitor monitor, View view, String secret, boolean runtimeOnly,
            ApplicationCenter.Issued issued) {
        try {
            return new Snapshot(view, view.admin() ? monitor.view(secret) : null, issued);
        } catch (SystemFailure failure) {
            // 缩短有效期或降低会话数可能立即结束刚才提交策略的管理员会话。
            // 已落盘的变更应回执成功，失效会话只获得版本号，不能再读取任何快照数据。
            if (!runtimeOnly && failure.status == 401) {
                return Map.of("revision", view.revision(), "signedOut", true);
            }
            throw failure;
        }
    }

    private Object dispatch(HttpServletRequest request, UUID actor, String secret, String section, String id,
            JsonNode input) {
        String method = request.getMethod();
        if (section.equals("uploads")) {
            return service.uploads().execute(service, actor, secret, method.equals("GET") ? 0 : revision(request), method, id, input);
        }
        if (method.equals("GET")) {
            return switch (section) {
                case "files" -> service.download(actor, id);
                case "options" -> service.options(actor, id);
                case "preview", "archive" -> service.generate(actor, id, section.equals("archive"));
                default -> service.read(actor);
            };
        }
        if (method.equals("DELETE") && section.equals("logout") && id == null) {
            service.monitor(actor).logout(actor.toString(), secret);
            return Map.of("signedOut", true);
        }
        if (method.equals("DELETE") && section.equals("online") && id != null) {
            View current = service.read(actor);
            if (!current.admin()) {
                throw SystemFailure.denied();
            }
            service.monitor(actor).kick(id, secret);
            return current;
        }
        if (section.equals("tenants") && method.equals("POST") && id == null) {
            View current = service.read(actor);
            if (current.tenancy() == null) {
                throw SystemFailure.denied();
            }
            var tenant = SystemService.parse(input, TenantCenter.Tenant.class);
            UUID administrator;
            try {
                administrator = UUID.fromString(tenant.adminId());
            } catch (IllegalArgumentException invalid) {
                throw SystemFailure.invalid("管理员标识须为规范小写 UUID");
            }
            if (!access.systemRegistered(administrator)) {
                throw SystemFailure.invalid("请从本机私有登记中选择租户管理员");
            }
        }
        return service.commit(actor, revision(request), method, section, id, input);
    }

    private static void validateRequest(HttpServletRequest request, String method, String section, String id) {
        if (!sameOrigin(request)) {
            throw SystemFailure.denied();
        }
        String path = API + "/" + section + (id == null ? "" : "/" + id);
        if ("GET".equals(method)) {
            path = switch (section) {
                case "uploads", "captcha" -> path;
                case "options" -> API + "/dictionaries/" + id + "/options";
                case "files" -> path + "/content";
                case "open" -> API + (id == null ? "/open/status" : "/open/dictionaries/" + id + "/options");
                case "preview", "archive" -> API + "/generator/" + id + "/" + section;
                default -> API;
            };
        }
        if (request.getQueryString() != null || request.getHeader("Content-Encoding") != null
                || !request.getRequestURI().equals(path)
                || Collections.list(request.getHeaderNames()).stream()
                        .anyMatch(key -> RESERVED.stream().anyMatch(key::equalsIgnoreCase))) {
            throw badRequest();
        }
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
            String uri = request.getRequestURI();
            boolean binary = method.equals("PUT") && (uri.equals(API + "/avatar")
                    || uri.startsWith(API + "/brandImages/") || uri.startsWith(API + "/uploads/"));
            JsonNode input = binary ? ProtocolJson.readWithFileContent(request.getInputStream(), 65_536)
                    : uri.equals(API + "/files") && method.equals("POST")
                    ? ProtocolJson.readWithFileContent(request.getInputStream(), 512 * 1024)
                    : ProtocolJson.read(request.getInputStream(), request.getRequestURI().startsWith(API + "/imports/")
                            ? 512 * 1024 : 65_536);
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
