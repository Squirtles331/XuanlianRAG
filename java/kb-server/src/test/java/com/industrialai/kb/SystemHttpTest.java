package com.industrialai.kb;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.support.RegistryFixture;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.CleanupMode;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/**
 * 通过真实环回 HTTP 验证本机管理台的授权、版本控制和停用。
 *
 * <p>虚构主体使用独立临时凭据，全部状态仅存在本次测试的 Windows 私有目录中。
 * 修改授权或新增开发配置的用例使用独立实例，按真实操作顺序检查同一凭据的权限变化。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles("dev")
@DirtiesContext
@Execution(ExecutionMode.SAME_THREAD)
class SystemHttpTest {

    private static final String API = "/api/v1/system";
    private static final String SESSION = "X-System-Session";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient CLIENT = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
    private static final UUID ADMIN = UUID.randomUUID();
    private static final UUID EDITOR = UUID.randomUUID();
    private static final UUID TENANT_ADMIN = UUID.randomUUID();
    private static final String SYSTEM_TOKEN = token();
    private static final String MOBILE_TOKEN = token();
    private static final String TERMINAL_TOKEN = token();
    private static final String ADMIN_TOKEN = token();
    private static final String EDITOR_TOKEN = token();
    private static final String ADMIN_DELEGATION = token();
    private static final String EDITOR_DELEGATION = token();
    private static final String ROLE = """
            {"id":"editor","name":"字典维护","menuIds":["dictionaries"],"writeMenuIds":["dictionaries"],"enabled":true}
            """;
    private static final String DICTIONARY = """
            {"id":"status","name":"状态","enabled":true,
             "items":[{"label":"已启用","value":"enabled","sort":10,"enabled":true,"color":"blue"},
                      {"label":"撤下","value":"unused","sort":1,"enabled":false,"color":"blue"},
                      {"label":"待确认","value":"pending","sort":5,"enabled":true,"color":"blue"}]}
            """;

    // 容器关闭时先释放 system-state.lock，再由 JUnit 一并清理私有登记和快照。
    @TempDir(cleanup = CleanupMode.ALWAYS)
    static Path temporary;

    @LocalServerPort
    private int port;

    private final Map<String, String> sessions = new HashMap<>();

    @DynamicPropertySource
    static void registerIdentities(DynamicPropertyRegistry properties) throws IOException {
        Path directory = RegistryFixture.privateDirectory(temporary, "system-" + UUID.randomUUID());
        Path registry = directory.resolve("registry.json");
        Instant now = Instant.now();
        JSON.writeValue(registry.toFile(), Map.of("users", List.of(
                identity(ADMIN, ADMIN_TOKEN, ADMIN_DELEGATION, now), identity(EDITOR, EDITOR_TOKEN, EDITOR_DELEGATION, now)),
                "systemUsers", List.of(Map.of("subject", TENANT_ADMIN,
                        "browser", credential(SYSTEM_TOKEN, "kb-system", now),
                        "mobile", credential(MOBILE_TOKEN, "kb-system-mobile", now),
                        "terminal", credential(TERMINAL_TOKEN, "kb-system-terminal", now)))));
        properties.add("KB_DEV_ENABLED", () -> "true");
        properties.add("KB_JAVA_RUNTIME_DIR", directory::toString);
        properties.add("KB_JAVA_REGISTRY_FILE", registry::toString);
        properties.add("KB_SYSTEM_ADMIN", ADMIN::toString);
    }

    @Test
    void servesLoginAndItsLocalResourcesWithoutCredentials() throws Exception {
        // 单独运行 Maven 时允许省略前端构建。完整验收必须包含已打包的真实 Vue 入口和依赖。
        if (!Boolean.parseBoolean(System.getenv("KB_REQUIRE_ADMIN_UI"))
                && getClass().getResource("/admin-ui/index.html") == null) {
            send(request("/admin/"), 404);
            return;
        }
        var login = send(request("/admin/"), 200);
        assertThat(login.headers().firstValue("Content-Type").orElseThrow()).startsWith("text/html");
        assertThat(login.headers().firstValue("Content-Security-Policy").orElseThrow())
                .contains("default-src 'none'", "script-src 'self'", "worker-src 'self'", "style-src 'self'",
                        "connect-src 'self'", "media-src blob:", "frame-ancestors 'none'", "base-uri 'none'")
                .doesNotContain("unsafe-eval", "unsafe-inline");
        assertThat(login.headers().firstValue("Cache-Control")).contains("no-store");
        assertThat(login.headers().firstValue("X-Content-Type-Options")).contains("nosniff");
        assertThat(login.headers().firstValue("Referrer-Policy")).contains("no-referrer");
        assertThat(login.body()).contains("id=\"admin\"", "type=\"module\"", "rel=\"stylesheet\"")
                .doesNotContain("/system/", "/src/main.ts");
        var links = Pattern.compile("(?:src|href)=\"([^\"]+)\"").matcher(login.body());
        boolean hasStyles = false;
        boolean hasLogin = false;
        while (links.find()) {
            String path = links.group(1);
            assertThat(path).matches("/admin/assets/[A-Za-z0-9_-]+\\.(js|css)");
            var asset = send(request(path), 200);
            boolean style = path.endsWith(".css");
            hasStyles |= style;
            assertThat(asset.headers().firstValue("Content-Type").orElseThrow())
                    .startsWith(style ? "text/css" : "text/javascript");
            assertThat(asset.body()).isNotBlank();
            if (path.endsWith(".js") && path.startsWith("/admin/assets/index-")) {
                assertThat(asset.body()).contains(API);
                var chunk = Pattern.compile("Login-[A-Za-z0-9_-]+\\.js").matcher(asset.body());
                assertThat(chunk.find()).isTrue();
                var form = send(request("/admin/assets/" + chunk.group()), 200);
                assertThat(form.body()).contains("tenant-id", "username", "password", "captcha", "/swagger-ui/index.html");
                hasLogin = true;
            }
        }
        assertThat(hasStyles).isTrue();
        assertThat(hasLogin).isTrue();
    }

    @Test
    void oldConsoleAndItsResourcesAreNotServed() throws Exception {
        for (String path : List.of("/system", "/system/", "/system/console.html", "/system/pdf.mjs",
                "/system/pdf.worker.mjs", "/system/pdf.sandbox.mjs")) {
            send(request(path), 404);
        }
        for (String module : List.of("console", "notices", "files", "monitor", "workbench", "applications",
                "tasks", "generator", "channels", "tenancy", "analytics", "clients", "access", "sms-logs", "object-store")) {
            for (String suffix : List.of(".js", ".css")) {
                send(request("/system/" + module + suffix), 404);
            }
        }
    }

    @Test
    void servesOnlyTheTwoLocalPdfModules() throws Exception {
        for (String path : List.of("/admin/pdf.mjs", "/admin/pdf.worker.mjs")) {
            var src = send(request(path), 200);
            assertThat(src.headers().firstValue("Content-Type").orElseThrow()).contains("javascript");
            assertThat(src.headers().firstValue("Content-Security-Policy").orElseThrow())
                    .contains("default-src 'none'", "connect-src 'none'", "frame-ancestors 'none'");
            assertThat(src.headers().firstValue("Cache-Control")).contains("no-store");
            assertThat(src.headers().firstValue("X-Content-Type-Options")).contains("nosniff");
            assertThat(src.body()).contains("6.5.438");
            send(request(path + "?version=0"), 403);
            send(request(path).header("Origin", "http://example.invalid"), 403);
            send(request(path).header("Sec-Fetch-Site", "cross-site"), 403);
        }
        send(request("/admin/pdf.sandbox.mjs"), 404);
        send(request("/webjars/pdfjs-dist/6.5.438/build/pdf.min.mjs"), 404);
        send(request("/webjars/pdfjs-dist/6.5.438/build/pdf.worker.min.mjs"), 404);
    }

    @Test
    void adminAssetsOnlyAcceptLocalRequestsAndPackagedFiles() throws Exception {
        send(request("/admin/").header("Origin", "http://example.invalid"), 403);
        send(request("/admin/assets/application.js").header("Sec-Fetch-Site", "cross-site"), 403);
        send(request("/admin/?debug=1"), 403);
        send(request("/admin/assets/console.js.map"), 404);
        send(request("/admin/assets/not-packaged.js"), 404);
    }

    @Test
    void rejectsMissingCredentialsForeignOriginAndForgedRoles() throws Exception {
        api(request(API), 401);
        api(authenticated("", ADMIN_TOKEN), 401);
        login(ADMIN_TOKEN);
        String otherOrigin = "http://127.0.0.1:" + (port == 5173 ? 5174 : 5173);
        api(authenticated("", ADMIN_TOKEN).header("Origin", otherOrigin), 403);
        api(authenticated("", ADMIN_TOKEN).header("X-Role", "admin"), 400);
    }

    @Test
    void requiresOneStrongRevisionAndStrictRequestShape() throws Exception {
        login(ADMIN_TOKEN);
        api(authenticated("/settings", ADMIN_TOKEN).DELETE(), 428);
        for (String invalid : List.of("*", "1", "W/\"1\"", "\"01\"", "\"2147483648\"")) {
            api(authenticated("/settings", ADMIN_TOKEN).header("If-Match", invalid).DELETE(), 400);
        }
        api(authenticated("/settings", ADMIN_TOKEN).header("If-Match", "\"1\"").header("If-Match", "\"1\"")
                .DELETE(), 400);
        api(authenticated("?admin=true", ADMIN_TOKEN), 400);
        api(authenticated("", ADMIN_TOKEN).header("X-KB-Expected-Subject", EDITOR.toString()), 400);
        api(authenticated("", ADMIN_TOKEN).header("Sec-Fetch-Site", "cross-site"), 403);
        api(authenticated("/settings", ADMIN_TOKEN).header("If-Match", "\"1\"")
                .header("Content-Type", "text/plain").PUT(HttpRequest.BodyPublishers.ofString("{}")), 400);
    }

    @Test
    void uniqueSessionsSupportKickAndLogoutWithoutChangingTheConfigurationRevision() throws Exception {
        var first = login(ADMIN_TOKEN);
        String firstId = currentId(first);
        String firstSecret = sessions.get(ADMIN_TOKEN);
        var second = login(ADMIN_TOKEN);
        String secondId = currentId(second);
        String secondSecret = sessions.get(ADMIN_TOKEN);
        assertThat(firstSecret.equals(secondSecret)).isFalse();
        assertThat(firstId).isNotEqualTo(secondId);
        assertThat(second.toString().contains(firstSecret)).isFalse();
        assertThat(second.at("/monitor/sessions")).extracting(row -> row.path("publicId").textValue())
                .contains(firstId, secondId);
        api(authenticated("", ADMIN_TOKEN).header(SESSION, secondSecret), 401);
        api(authenticated("", ADMIN_TOKEN).setHeader(SESSION, firstId), 401);
        api(loginRequest(ADMIN_TOKEN).header(SESSION, secondSecret), 400);
        api(authenticated("/online/" + secondId, ADMIN_TOKEN).DELETE(), 409);
        var afterKick = api(authenticated("/online/" + firstId, ADMIN_TOKEN).DELETE(), 200);
        assertThat(afterKick.path("revision")).isEqualTo(first.path("revision"));
        assertThat(afterKick.at("/monitor/sessions")).extracting(row -> row.path("publicId").textValue())
                .contains(secondId).doesNotContain(firstId);
        api(authenticated("", ADMIN_TOKEN).setHeader(SESSION, firstSecret), 401);
        var current = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(currentId(current)).isEqualTo(secondId);
        assertThat(current.at("/monitor/logs")).extracting(row -> row.path("resource").textValue())
                .contains("login", "online");
        var logout = api(authenticated("/logout", ADMIN_TOKEN).DELETE(), 200);
        assertThat(logout.path("signedOut").booleanValue()).isTrue();
        api(authenticated("", ADMIN_TOKEN), 401);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void acknowledgesCommittedPolicyEvenWhenTheWriterSessionIsRevoked() throws Exception {
        var first = login(ADMIN_TOKEN);
        String older = sessions.get(ADMIN_TOKEN);
        var second = login(ADMIN_TOKEN);
        String newer = sessions.put(ADMIN_TOKEN, older);
        ObjectNode policy = first.path("security").deepCopy();
        policy.put("maxSessions", 1);
        int revision = first.path("revision").intValue();
        var result = write(ADMIN_TOKEN, "PUT", "/security", revision, policy.toString(), 200);
        assertThat(result.path("signedOut").booleanValue()).isTrue();
        assertThat(result.size()).isEqualTo(2);
        api(authenticated("", ADMIN_TOKEN), 401);
        sessions.put(ADMIN_TOKEN, newer);
        var current = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(current.path("security")).isEqualTo(policy);
        assertThat(currentId(current)).isEqualTo(currentId(second));
        assertThat(current.path("revision").intValue()).isEqualTo(revision + 1);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void failedLoginProtectionLeavesActiveSessionsUsable() throws Exception {
        // 此测试结束时销毁管理实例，其他测试不会继承失败计数、冷却期或配置版本。
        var initial = login(ADMIN_TOKEN);
        int limit = initial.at("/security/failureLimit").intValue();
        assertThat(limit).isEqualTo(5);
        for (int i = 0; i < limit; i++) {
            api(loginRequest(null), 401);
        }
        api(loginRequest(ADMIN_TOKEN), 429);
        var active = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(active.at("/monitor/logs/0/decision").textValue()).isEqualTo("RATE_LIMITED");
        assertThat(currentId(active)).isEqualTo(currentId(initial));
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void appKeysAreOneTimeOnlyAndRestrictedToNamedReadOnlyData() throws Exception {
        int revision = login(ADMIN_TOKEN).path("revision").intValue();
        String dictionary = DICTIONARY.replace("\"status\"", "\"app_state\"").replace("状态", "应用状态");
        write(ADMIN_TOKEN, "POST", "/dictionaries", revision++, dictionary, 200);
        String form = """
                {"name":"车间看板","enabled":true,"expiresAt":"%s",
                 "scopes":["status","dictionaries"],"dictionaryIds":["app_state"]}
                """.formatted(Instant.now().plusSeconds(1800));
        var saved = write(ADMIN_TOKEN, "POST", "/applications", revision++, form, 200);
        String key = saved.at("/issued/accessKey").textValue();
        String secret = saved.at("/issued/secretKey").textValue();
        String id = saved.at("/applications/items/0/id").textValue();
        assertThat(key != null && key.length() == 24 && secret != null && secret.length() == 43).isTrue();
        assertThat(saved.toString().contains("secretDigest")).isFalse();
        String path = "/applications/" + id;
        var status = api(application("/status", key, secret), 200);
        assertThat(status).isEqualTo(JSON.readTree("{\"status\":\"UP\"}"));
        var items = api(application("/dictionaries/app_state/options", key, secret), 200);
        assertThat(items.path("items").size()).isEqualTo(2);
        assertThat(items.size()).isEqualTo(1);
        api(application("/dictionaries/other/options", key, secret), 403);
        api(application("/status", key, secret).header("X-App-Key", key), 401);
        api(application("/status", key, secret).header("X-App-Secret", secret), 401);
        api(application("/status", key, secret).header("Origin", "https://outside.invalid"), 403);
        api(application("/status", key, secret).header("Authorization", "Bearer " + ADMIN_TOKEN), 400);
        api(application("/status", key, secret).header(SESSION, sessions.get(ADMIN_TOKEN)), 400);
        api(application("/status?extra=1", key, secret), 400);
        api(request(API).header("X-App-Key", key).header("X-App-Secret", secret), 400);
        api(request(API + "/open/status"), 401);
        write(ADMIN_TOKEN, "DELETE", "/dictionaries/app_state", revision, null, 409);
        write(ADMIN_TOKEN, "PUT", path, revision - 1, "{\"action\":\"rotate\"}", 412);
        api(application("/status", key, secret), 200);
        var rotated = write(ADMIN_TOKEN, "PUT", path, revision++, "{\"action\":\"rotate\"}", 200);
        String replacement = rotated.at("/issued/secretKey").textValue();
        assertThat(replacement != null && !replacement.equals(secret)).isTrue();
        api(application("/status", key, secret), 401);
        api(application("/status", key, replacement), 200);
        var current = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(current.has("issued")).isFalse();
        String serialized = current.toString();
        assertThat(serialized.contains(secret) || serialized.contains(replacement)
                || serialized.contains("secretDigest")).isFalse();
        var disabled = write(ADMIN_TOKEN, "PUT", path, revision++, form.replace("true", "false"), 200);
        assertThat(disabled.has("issued")).isFalse();
        api(application("/status", key, replacement), 401);
        write(ADMIN_TOKEN, "DELETE", path, revision++, null, 200);
        api(application("/status", key, replacement), 401);
        write(ADMIN_TOKEN, "DELETE", "/dictionaries/app_state", revision, null, 200);
    }

    private HttpRequest.Builder application(String path, String key, String secret) {
        return request(API + "/open" + path).header("X-App-Key", key).header("X-App-Secret", secret);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void generatorReturnsTheSavedCodeAndTaskActionsAreVersioned() throws Exception {
        int revision = login(ADMIN_TOKEN).path("revision").intValue();
        String form = """
                {"name":"设备记录","table":"asset_device","packageName":"com.example.asset",
                 "className":"Device","client":true,"columns":[
                  {"name":"id","property":"id","type":"BIGINT","nullable":false},
                  {"name":"device_name","property":"deviceName","type":"VARCHAR","nullable":false}]}
                """;
        var saved = write(ADMIN_TOKEN, "POST", "/generator", revision++, form, 200);
        var path = "/generator/" + saved.at("/generator/plans/0/id").textValue();
        var preview = api(authenticated(path + "/preview", ADMIN_TOKEN), 200);
        assertThat(preview.path("files").size()).isEqualTo(7);
        assertThat(preview.at("/files/5/path").textValue()).isEqualTo("client/DevicePage.vue");
        assertThat(preview.at("/files/0/content").textValue()).contains("record Device", "deviceName");
        var archive = api(authenticated(path + "/archive", ADMIN_TOKEN), 200);
        assertThat(archive.path("name").textValue()).isEqualTo("asset_device.zip");
        assertThat(Base64.getDecoder().decode(archive.path("content").textValue())).startsWith((byte) 'P', (byte) 'K');
        write(ADMIN_TOKEN, "DELETE", path, revision++, null, 200);
        api(authenticated(path + "/preview", ADMIN_TOKEN), 404);
        api(authenticated(path + "/archive", ADMIN_TOKEN), 404);
        var task = write(ADMIN_TOKEN, "POST", "/tasks", revision++, """
                {"name":"巡检","handler":"inventory","schedule":"fixed","expression":"3600","enabled":true}
                """, 200);
        String job = "/tasks/" + task.at("/tasks/jobs/0/id").textValue();
        var queued = write(ADMIN_TOKEN, "PUT", job, revision++, "{\"action\":\"run\"}", 200);
        String stop = "{\"action\":\"stop\",\"logId\":\"" + queued.at("/tasks/logs/0/id").textValue() + "\"}";
        write(ADMIN_TOKEN, "PUT", job, revision - 1, stop, 412);
        var stopped = write(ADMIN_TOKEN, "PUT", job, revision++, stop, 200);
        assertThat(stopped.at("/tasks/logs/0/status").textValue()).isEqualTo("STOPPED");
        var retry = write(ADMIN_TOKEN, "PUT", job, revision++, stop.replace("stop", "retry"), 200);
        assertThat(retry.at("/tasks/logs/0/trigger").textValue()).isEqualTo("RETRY");
        write(ADMIN_TOKEN, "DELETE", job, revision, null, 200);
    }

    @Test
    void grantsDictionaryAccessOnlyAndRevokesItImmediatelyWhenDisabled() throws Exception {
        login(ADMIN_TOKEN);
        var initial = api(authenticated("", ADMIN_TOKEN).header("Origin", origin()), 200);
        assertThat(initial.path("admin").booleanValue()).isTrue();
        assertThat(initial.path("displayName").textValue()).isEqualTo("本机管理员");
        assertThat(initial.path("revision").intValue()).isOne();
        assertThat(initial.path("writable")).extracting(JsonNode::textValue)
                .containsExactlyInAnyOrder("users", "roles", "departments", "menus", "dictionaries", "settings");
        assertThat(initial.at("/settings/pageSize").intValue()).isEqualTo(10);
        assertThat(initial.at("/settings/title").textValue()).isEqualTo("工业知识库");
        assertThat(initial.at("/settings/copyright").textValue()).isEmpty();
        assertThat(initial.path("menus")).extracting(menu -> menu.path("id").textValue()).contains("dictionaries");
        for (String collection : List.of("users", "roles", "departments", "dictionaries")) {
            assertThat(initial.path(collection)).isEqualTo(JSON.createArrayNode());
        }
        api(authenticated("", EDITOR_TOKEN), 403);
        api(loginRequest(EDITOR_TOKEN), 403);

        // 重复键和旧版本均不得产生写入，下一次合法提交仍消费原版本。
        String repeatedKey = ROLE.replace("{", "{\"id\":\"unexpected\",");
        write(ADMIN_TOKEN, "POST", "/roles", 1, repeatedKey, 400);
        var roleSaved = write(ADMIN_TOKEN, "POST", "/roles", 1, ROLE, 200);
        assertThat(roleSaved.path("roles")).containsExactly(JSON.readTree(ROLE));
        write(ADMIN_TOKEN, "POST", "/users", 1, editor(true), 412);
        api(authenticated("", EDITOR_TOKEN), 403);
        var granted = write(ADMIN_TOKEN, "POST", "/users", 2, editor(true), 200);
        assertThat(granted.path("users").equals(JSON.createArrayNode().add(JSON.readTree(editor(true))))).isTrue();

        // 用户列表在读取及写入回执中都必须隐藏。即使目标是本人，也不能自行改写系统用户。
        var editorLogin = login(EDITOR_TOKEN);
        assertThat(editorLogin.path("monitor").isNull()).isTrue();
        assertThat(editorLogin.path("security").isNull()).isTrue();
        for (String section : List.of("applications", "generator", "tasks")) {
            assertThat(editorLogin.path(section).isNull()).isTrue();
            write(EDITOR_TOKEN, "POST", "/" + section, 3, "{}", 403);
        }
        api(authenticated("/generator/unknown/preview", EDITOR_TOKEN), 403);
        api(authenticated("/generator/unknown/archive", EDITOR_TOKEN), 403);
        api(authenticated("", EDITOR_TOKEN).setHeader(SESSION, sessions.get(ADMIN_TOKEN)), 401);
        api(authenticated("", ADMIN_TOKEN).setHeader(SESSION, sessions.get(EDITOR_TOKEN)), 401);
        api(authenticated("/online/" + currentId(initial), EDITOR_TOKEN).DELETE(), 403);
        write(EDITOR_TOKEN, "PUT", "/security", 3, initial.path("security").toString(), 403);
        write(EDITOR_TOKEN, "DELETE", "/security", 3, null, 403);
        var view = api(authenticated("", EDITOR_TOKEN), 200);
        assertThat(view.path("monitor").isNull()).isTrue();
        assertThat(view.path("admin")).isEqualTo(JSON.getNodeFactory().booleanNode(false));
        assertThat(view.path("displayName").textValue()).isEqualTo("字典编辑员");
        assertThat(view.path("writable")).extracting(JsonNode::textValue).containsExactly("dictionaries");
        assertThat(view.path("menus")).extracting(menu -> menu.path("target").textValue()).containsExactly("dictionaries");
        assertThat(view.path("users")).isEqualTo(JSON.createArrayNode());
        assertThat(view.path("roles")).isEqualTo(JSON.createArrayNode());
        write(EDITOR_TOKEN, "PUT", "/users/" + EDITOR, 3, editor(false), 403);
        var saved = write(EDITOR_TOKEN, "POST", "/dictionaries", 3, DICTIONARY, 200);
        assertThat(saved.path("monitor").isNull()).isTrue();
        assertThat(saved.path("users")).isEqualTo(JSON.createArrayNode());
        assertThat(saved.path("dictionaries")).containsExactly(JSON.readTree(DICTIONARY));
        var readBack = api(authenticated("", EDITOR_TOKEN), 200);
        assertThat(readBack.path("dictionaries")).containsExactly(JSON.readTree(DICTIONARY));
        var options = api(authenticated("/dictionaries/status/options", EDITOR_TOKEN), 200);
        assertThat(options.path("items")).isEqualTo(JSON.readTree("""
                [{"label":"待确认","value":"pending"},{"label":"已启用","value":"enabled"}]
                """));

        var disabled = write(ADMIN_TOKEN, "PUT", "/users/" + EDITOR, 4, editor(false), 200);
        assertThat(disabled.path("users").equals(JSON.createArrayNode().add(JSON.readTree(editor(false))))).isTrue();
        api(authenticated("", EDITOR_TOKEN), 403);
        api(authenticated("/dictionaries/status/options", EDITOR_TOKEN), 403);
        write(EDITOR_TOKEN, "DELETE", "/dictionaries/status", 5, null, 403);
        var finalView = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(finalView.path("revision").intValue()).isEqualTo(5);
        assertThat(finalView.path("dictionaries")).containsExactly(JSON.readTree(DICTIONARY));
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void tenantScopeControlsEveryRouteAndSystemOnlyAccountsCannotDelegate() throws Exception {
        int revision = login(ADMIN_TOKEN).path("revision").intValue();
        api(loginRequest(SYSTEM_TOKEN), 403);
        send(request("/api/v1/kb/knowledge-spaces").header("Authorization", "Bearer " + SYSTEM_TOKEN), 401);
        String plan = """
                {"id":"team","name":"部门版","enabled":true,"features":["mail","sms","organization"],
                 "description":"","maxUsers":2}
                """;
        String tenant = """
                {"id":"plant","name":"测试工厂","planId":"team","enabled":true,"phone":"","contact":"",
                 "adminId":"%s","expiresAt":"%s"}
                """;
        var expiry = Instant.now().plusSeconds(3600);
        write(ADMIN_TOKEN, "POST", "/plans", revision++, plan, 200);
        write(ADMIN_TOKEN, "POST", "/tenants", revision, tenant.formatted(UUID.randomUUID(), expiry), 422);
        var platform = write(ADMIN_TOKEN, "POST", "/tenants", revision++, tenant.formatted(TENANT_ADMIN, expiry), 200);
        assertThat(platform.at("/tenancy/tenants/0/members").intValue()).isOne();
        assertThat(platform.at("/tenancy/spaces").isMissingNode()).isTrue();
        var branch = login(SYSTEM_TOKEN);
        assertThat(branch.at("/tenant/id").textValue()).isEqualTo("plant");
        assertThat(branch.at("/monitor/sessions")).hasSize(1);
        assertThat(branch.at("/monitor/logs")).isEmpty();
        assertThat(branch.path("writable")).extracting(JsonNode::asText)
                .containsExactly("users", "roles", "departments", "menus");
        for (String field : List.of("tenancy", "generator", "tasks", "files", "notices", "applications")) {
            assertThat(branch.path(field).isNull()).isTrue();
        }
        int local = branch.path("revision").intValue();
        for (String path : List.of("/tenants", "/plans", "/dictionaries", "/settings", "/files",
                "/applications", "/tasks", "/generator", "/inbox", "/notices", "/branding", "/storage")) {
            write(SYSTEM_TOKEN, "POST", path, local, "{}", 403);
        }
        api(authenticated("/dictionaries/phase/options", SYSTEM_TOKEN), 403);
        api(authenticated("/files/random/content", SYSTEM_TOKEN), 403);
        api(authenticated("/generator/random/archive", SYSTEM_TOKEN), 403);
        api(authenticated("", SYSTEM_TOKEN).header("X-Tenant-Id", "platform"), 400);
        api(authenticated("", SYSTEM_TOKEN).setHeader(SESSION, sessions.get(ADMIN_TOKEN)), 401);
        api(authenticated("/online/" + currentId(branch), ADMIN_TOKEN).DELETE(), 404);
        api(authenticated("/online/" + currentId(platform), SYSTEM_TOKEN).DELETE(), 404);

        String sms = """
                {"name":"示例短信","provider":"ALIYUN","signature":"测试工厂","templateId":"SMS_10001",
                 "appId":"","accessKeyRef":"KB_SMS_FACTORY_ID","secretRef":"KB_SMS_FACTORY_KEY",
                 "enabled":true,"primary":true}
                """;
        String mail = """
                {"name":"示例邮件","host":"smtp.example.com","port":465,"tls":"SSL","from":"test@example.com",
                 "sender":"业务提醒","usernameRef":"KB_MAIL_FACTORY_USER","passwordRef":"KB_MAIL_FACTORY_PASSWORD",
                 "enabled":true,"primary":true}
                """;
        write(SYSTEM_TOKEN, "POST", "/sms", local, sms.replace("secretRef", "secret"), 422);
        write(SYSTEM_TOKEN, "POST", "/mail", local, mail.replace("passwordRef", "password"), 422);
        var saved = write(SYSTEM_TOKEN, "POST", "/sms", local++, sms, 200);
        var smsId = saved.at("/channels/sms/0/id").textValue();
        var configured = write(SYSTEM_TOKEN, "POST", "/mail", local++, mail, 200);
        assertThat(configured.at("/channels/mail/0/primary").booleanValue()).isTrue();
        var root = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(root.at("/channels/mail")).isEmpty();
        assertThat(root.toString()).doesNotContain("KB_MAIL_FACTORY", "KB_SMS_FACTORY", "示例短信");
        write(ADMIN_TOKEN, "DELETE", "/sms/" + smsId, revision, null, 404);
        write(ADMIN_TOKEN, "PUT", "/plans/team", revision++, plan.replace("\"mail\",", ""), 200);
        var reduced = api(authenticated("", SYSTEM_TOKEN), 200);
        assertThat(reduced.at("/channels/mail").isMissingNode()).isTrue();
        assertThat(reduced.at("/channels/sms")).hasSize(1);
        assertThat(reduced.path("revision").intValue()).isEqualTo(local + 1);
        write(SYSTEM_TOKEN, "DELETE", "/sms/" + smsId, local, null, 412);
        write(SYSTEM_TOKEN, "POST", "/mail", local + 1, mail, 403);
        write(ADMIN_TOKEN, "PUT", "/plans/team", revision++, plan.replace("true", "false"), 200);
        api(authenticated("", SYSTEM_TOKEN), 403);
        write(ADMIN_TOKEN, "PUT", "/plans/team", revision, plan, 200);
        api(authenticated("", SYSTEM_TOKEN), 401);
        assertThat(login(SYSTEM_TOKEN).at("/channels/mail/0/name").textValue()).isEqualTo("示例邮件");
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void tenantSessionsResetPlatformFailuresWithoutDelegatingTheGlobalLock() throws Exception {
        registerNorthTenant();
        for (int i = 0; i < 4; i++) {
            api(loginRequest(null), 401);
        }
        var tenant = login(SYSTEM_TOKEN);
        int local = tenant.path("revision").intValue();
        ObjectNode policy = tenant.path("security").deepCopy();
        assertThat(policy).hasSize(3);
        assertThat(policy.has("failureLimit") || policy.has("lockSeconds")).isFalse();
        write(SYSTEM_TOKEN, "PUT", "/security", local, policy.deepCopy().put("failureLimit", 3).toString(), 422);
        write(SYSTEM_TOKEN, "PUT", "/security", local, policy.deepCopy().put("lockSeconds", 10).toString(), 422);
        policy.put("idleMinutes", 7);
        var updated = write(SYSTEM_TOKEN, "PUT", "/security", local++, policy.toString(), 200);
        assertThat(updated.path("security")).isEqualTo(policy);
        var defaults = write(SYSTEM_TOKEN, "DELETE", "/security", local, null, 200);
        assertThat(defaults.path("security")).isEqualTo(tenant.path("security"));
        for (int i = 0; i < 5; i++) {
            api(loginRequest(null), 401);
        }
        api(loginRequest(MOBILE_TOKEN), 429);
        api(loginRequest(ADMIN_TOKEN), 429);
        api(authenticated("", SYSTEM_TOKEN), 200);
    }

    private void registerNorthTenant() throws Exception {
        int revision = login(ADMIN_TOKEN).path("revision").intValue();
        write(ADMIN_TOKEN, "POST", "/plans", revision++, """
                {"id":"small","name":"基础版","enabled":true,"features":["settings"],
                 "description":"","maxUsers":3}
                """, 200);
        write(ADMIN_TOKEN, "POST", "/tenants", revision, """
                {"id":"north","name":"北厂","planId":"small","enabled":true,"phone":"","contact":"",
                 "adminId":"%s","expiresAt":"%s"}
                """.formatted(TENANT_ADMIN, Instant.now().plusSeconds(3600)), 200);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void serverBoundClientPoliciesApplyImmediatelyToTheSelectedTenantOnly() throws Exception {
        registerNorthTenant();
        var browser = login(SYSTEM_TOKEN);
        int local = browser.get("revision").intValue();
        var mobile = login(MOBILE_TOKEN);
        var terminal = login(TERMINAL_TOKEN);
        assertThat(mobile.at("/monitor/sessions/1/client").asText()).isEqualTo("mobile");
        assertThat(terminal.at("/monitor/sessions/2/client").asText()).isEqualTo("terminal");
        for (String alternate : List.of(MOBILE_TOKEN, TERMINAL_TOKEN)) {
            send(request("/api/v1/kb/knowledge-spaces").header("Authorization", "Bearer " + alternate), 401);
            api(authenticated("", alternate).setHeader(SESSION, sessions.get(SYSTEM_TOKEN)), 401);
        }
        String block = """
                {"id":"terminal","enabled":false,"idleMinutes":1,"sessionMinutes":2}
                """;
        write(SYSTEM_TOKEN, "PUT", "/clients/web", local, block.replace("terminal", "web"), 422);
        write(SYSTEM_TOKEN, "PUT", "/clients/terminal", local, block.replace("\"sessionMinutes\":2", "\"sessionMinutes\":0"), 422);
        var blocked = write(SYSTEM_TOKEN, "PUT", "/clients/terminal", local++, block, 200);
        assertThat(blocked.at("/monitor/sessions")).hasSize(2);
        assertThat(api(authenticated("", ADMIN_TOKEN), 200).at("/clients/2/enabled").asBoolean()).isTrue();
        api(authenticated("", MOBILE_TOKEN), 200);
        api(authenticated("", TERMINAL_TOKEN), 401);
        api(loginRequest(TERMINAL_TOKEN), 403);
        write(SYSTEM_TOKEN, "DELETE", "/clients/terminal", local, null, 200);
        api(authenticated("", TERMINAL_TOKEN), 401);
        assertThat(login(TERMINAL_TOKEN).at("/clients/2/sessionMinutes").asInt()).isEqualTo(120);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void sessionRotationInvalidatesBothOldHeadersAndHonoursRevocation() throws Exception {
        var first = send(loginRequest(ADMIN_TOKEN), 200);
        String access = first.headers().firstValue(SESSION).orElseThrow();
        String refresh = first.headers().firstValue("X-System-Refresh").orElseThrow();
        assertThat(first.body()).doesNotContain(access, refresh);
        sessions.put(ADMIN_TOKEN, access);
        api(authenticated("", ADMIN_TOKEN).header("X-System-Refresh", refresh), 400);
        api(refreshRequest(EDITOR_TOKEN, refresh), 403);
        var rotated = send(refreshRequest(ADMIN_TOKEN, refresh), 200);
        String nextAccess = rotated.headers().firstValue(SESSION).orElseThrow();
        String nextRefresh = rotated.headers().firstValue("X-System-Refresh").orElseThrow();
        assertThat(nextAccess).isNotEqualTo(access);
        assertThat(nextRefresh).isNotEqualTo(refresh);
        assertThat(rotated.body()).doesNotContain(nextAccess, nextRefresh);
        assertThat(currentId(payload(rotated, 200))).isEqualTo(currentId(payload(first, 200)));
        api(authenticated("", ADMIN_TOKEN), 401);
        api(refreshRequest(ADMIN_TOKEN, refresh), 401);
        sessions.put(ADMIN_TOKEN, nextAccess);
        api(authenticated("/logout", ADMIN_TOKEN).DELETE(), 200);
        api(refreshRequest(ADMIN_TOKEN, nextRefresh), 401);
    }

    private HttpRequest.Builder refreshRequest(String bearer, String refresh) {
        return request(API + "/refresh").header("Authorization", "Bearer " + bearer)
                .header("X-System-Refresh", refresh).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("{}"));
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void captchaAndLocalPasswordsSupplementTheOriginalIdentity() throws Exception {
        int version = login(ADMIN_TOKEN).path("revision").asInt();
        write(ADMIN_TOKEN, "POST", "/roles", version++, ROLE, 200);
        write(ADMIN_TOKEN, "POST", "/users", version++, editor(true), 200);
        var policy = api(authenticated("", ADMIN_TOKEN), 200).at("/account/policy").deepCopy();
        ((ObjectNode) policy).put("captcha", true);
        write(ADMIN_TOKEN, "PUT", "/accountPolicy", version++, policy.toString(), 200);
        var captcha = api(request(API + "/captcha"), 200);
        assertThat(captcha.path("png").asText()).startsWith("iVBOR");
        assertThat(captcha.has("answer")).isFalse();
        api(loginRequest(EDITOR_TOKEN), 422);
        // 未通过验证码时，平台、租户、未登记账号都不能进入密码核验。
        api(passwordLogin("", "admin", token()), 422);
        var formWithCode = JSON.createObjectNode().put("tenantId", "north").put("username", "operator")
                .put("password", token()).put("captchaId", captcha.get("id").textValue()).put("captcha", "00000");
        for (int i = 0; i < 2; i++) {
            var rejected = send(loginRequest(null).POST(HttpRequest.BodyPublishers.ofString(formWithCode.toString())), 422);
            assertThat(JSON.readTree(rejected.body()).path("code").asText()).isEqualTo("CAPTCHA_REQUIRED");
            assertThat(rejected.headers().allValues(SESSION)).isEmpty();
        }
        write(ADMIN_TOKEN, "DELETE", "/accountPolicy", version++, null, 200);
        var user = login(EDITOR_TOKEN);
        assertThat(user.at("/account/policy").isNull()).isTrue();
        write(EDITOR_TOKEN, "PUT", "/accountPolicy", version, policy.toString(), 403);
        String temp = token() + "A9";
        String secret = token() + "A9";
        var saved = write(ADMIN_TOKEN, "PUT", "/resets/" + EDITOR, version++,
                JSON.createObjectNode().put("replacement", temp).toString(), 200);
        assertThat(saved.toString()).doesNotContain(temp, "hashes", "salt");
        api(authenticated("", EDITOR_TOKEN), 401);
        api(loginRequest(EDITOR_TOKEN), 401);
        ObjectNode form = JSON.createObjectNode().put("password", temp);
        api(loginRequest(EDITOR_TOKEN).POST(HttpRequest.BodyPublishers.ofString(form.toString())), 422);
        form.put("replacement", secret);
        var changed = send(loginRequest(EDITOR_TOKEN).POST(HttpRequest.BodyPublishers.ofString(form.toString())), 200);
        sessions.put(EDITOR_TOKEN, changed.headers().firstValue(SESSION).orElseThrow());
        var view = payload(changed, 200);
        assertThat(view.at("/account/configured").asBoolean()).isTrue();
        assertThat(view.toString()).doesNotContain(temp, secret, "hashes", "salt");
        assertThat(view.path("revision").asInt()).isEqualTo(++version);
        write(EDITOR_TOKEN, "PUT", "/password", version,
                JSON.createObjectNode().put("current", secret).put("replacement", temp).toString(), 422);
        api(authenticated("", EDITOR_TOKEN), 200);
        String next = token() + "B2";
        var result = write(EDITOR_TOKEN, "PUT", "/password", version,
                JSON.createObjectNode().put("current", secret).put("replacement", next).toString(), 200);
        assertThat(result.path("signedOut").asBoolean()).isTrue();
        assertThat(result.has("settings")).isFalse();
        api(authenticated("", EDITOR_TOKEN), 401);
        form.remove("replacement");
        api(loginRequest(EDITOR_TOKEN).POST(HttpRequest.BodyPublishers.ofString(form.put("password", secret).toString())), 401);
        send(loginRequest(EDITOR_TOKEN).POST(HttpRequest.BodyPublishers.ofString(form.put("password", next).toString())), 200);
        var audit = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(audit.at("/monitor/logs/0/http/json").asBoolean()).isTrue();
        assertThat(audit.at("/monitor/logs/0/http/status").asInt()).isEqualTo(200);
        assertThat(audit.toString()).doesNotContain(next, secret, temp, "X-System-Refresh", "Authorization");
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void operationsAreEnforcedEvenWhenTheCallerKnowsTheResourceUrl() throws Exception {
        int version = login(ADMIN_TOKEN).path("revision").asInt();
        ObjectNode role = (ObjectNode) JSON.readTree(ROLE);
        var permissions = role.putObject("access").put("scope", "SELF");
        permissions.putArray("departments");
        permissions.putArray("actions").add("dictionaries.create");
        write(ADMIN_TOKEN, "POST", "/roles", version++, role.toString(), 200);
        write(ADMIN_TOKEN, "POST", "/users", version++, editor(true), 200);
        var view = login(EDITOR_TOKEN);
        assertThat(view.path("actions")).extracting(JsonNode::textValue).containsExactly("dictionaries.create");
        write(EDITOR_TOKEN, "POST", "/dictionaries", version++, DICTIONARY, 200);
        write(EDITOR_TOKEN, "PUT", "/dictionaries/status", version, DICTIONARY, 403);
        write(EDITOR_TOKEN, "DELETE", "/dictionaries/status", version, null, 403);
        write(EDITOR_TOKEN, "POST", "/smsLogs", version, "{}", 403);
        write(EDITOR_TOKEN, "PUT", "/brandImages/logo", version, "{}", 403);
        assertThat(view.path("smsLogs").isNull()).isTrue();
    }

    private HttpRequest.Builder passwordLogin(String tenantId, String username, String password) {
        var form = JSON.createObjectNode().put("tenantId", tenantId).put("username", username).put("password", password);
        return loginRequest(null).POST(HttpRequest.BodyPublishers.ofString(form.toString()));
    }

    private void enroll(String bearer, String username, String password) throws Exception {
        int revision = login(bearer).path("revision").asInt();
        var form = JSON.createObjectNode().put("username", username).put("current", "").put("replacement", password);
        assertThat(write(bearer, "PUT", "/password", revision, form.toString(), 200).path("signedOut").asBoolean()).isTrue();
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void sameNameInTwoSpacesRequiresMatchingPasswordAndCannotSwitchSpace() throws Exception {
        registerNorthTenant();
        String platformPassword = token() + "A9", tenantPassword = token() + "B8";
        enroll(ADMIN_TOKEN, "admin", platformPassword);
        enroll(SYSTEM_TOKEN, "admin", tenantPassword);
        var platform = send(passwordLogin("", "admin", platformPassword), 200);
        String platformId = platform.headers().firstValue(SESSION).orElseThrow();
        assertThat(payload(platform, 200).path("tenant").isNull()).isTrue();
        var tenant = send(passwordLogin("north", "admin", tenantPassword), 200);
        String tenantId = tenant.headers().firstValue(SESSION).orElseThrow();
        var view = payload(tenant, 200);
        assertThat(view.at("/tenant/id").asText()).isEqualTo("north");
        assertThat(view.at("/account/username").asText()).isEqualTo("admin");
        assertThat(view.path("tenancy").isNull()).isTrue();
        api(passwordLogin("north", "admin", platformPassword), 401);
        api(passwordLogin("", "admin", tenantPassword), 401);
        api(passwordLogin("unknown", "admin", tenantPassword), 401);
        api(passwordLogin("north", "admin", tenantPassword).header("Authorization", "Bearer " + SYSTEM_TOKEN), 400);
        api(request(API).header(SESSION, tenantId).header("X-Tenant-Id", "other"), 400);
        api(request(API).header(SESSION, tenantId).header("Authorization", "Bearer " + SYSTEM_TOKEN), 401);
        var latest = api(request(API).header(SESSION, platformId), 200);
        var plan = (ObjectNode) latest.at("/tenancy/plans/0");
        plan.put("enabled", false);
        api(request(API + "/plans/small").header(SESSION, platformId)
                .header("If-Match", "\"" + latest.path("revision").asInt() + "\"")
                .header("Content-Type", "application/json").PUT(HttpRequest.BodyPublishers.ofString(plan.toString())), 200);
        api(request(API).header(SESSION, tenantId), 401);
        api(passwordLogin("north", "admin", tenantPassword), 401);
        api(request(API).header(SESSION, platformId), 200);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void passwordSessionRotatesWithNoRegistrySecretAndCannotBeMixed() throws Exception {
        String password = token() + "Z9";
        api(passwordLogin("", "admin", password), 401);
        enroll(ADMIN_TOKEN, "operator", password);
        var response = send(passwordLogin("", "operator", password), 200);
        String session = response.headers().firstValue(SESSION).orElseThrow();
        String refresh = response.headers().firstValue("X-System-Refresh").orElseThrow();
        checkNotEchoed(response, password);
        api(request(API).header(SESSION, session), 200);
        api(request(API).header(SESSION, refresh), 401);
        var renew = request(API + "/refresh").header("Content-Type", "application/json")
                .header("X-System-Refresh", refresh).POST(HttpRequest.BodyPublishers.ofString("{}"));
        var rotated = send(renew, 200);
        String active = rotated.headers().firstValue(SESSION).orElseThrow();
        api(renew, 401);
        api(request(API).header(SESSION, session), 401);
        api(request(API + "/logout").header(SESSION, active).DELETE(), 200);
        api(request(API).header(SESSION, active), 401);
        var dev = send(loginRequest(ADMIN_TOKEN).POST(HttpRequest.BodyPublishers.ofString(
                JSON.createObjectNode().put("password", password).toString())), 200);
        api(request(API).header(SESSION, dev.headers().firstValue(SESSION).orElseThrow()), 401);
    }

    @Test
    @DirtiesContext(methodMode = DirtiesContext.MethodMode.AFTER_METHOD)
    void namedMemberMustReplaceTemporaryPasswordBeforeAccessingProtectedData() throws Exception {
        int revision = login(ADMIN_TOKEN).path("revision").asInt();
        write(ADMIN_TOKEN, "POST", "/roles", revision++, ROLE, 200);
        write(ADMIN_TOKEN, "POST", "/users", revision++, editor(true), 200);
        String temp = token() + "A1", replacement = token() + "Z9";
        ObjectNode body = JSON.createObjectNode().put("username", "admin").put("replacement", temp);
        write(ADMIN_TOKEN, "PUT", "/resets/" + EDITOR, revision, body.toString(), 422);
        body.put("username", "editor_01");
        write(ADMIN_TOKEN, "PUT", "/resets/" + EDITOR, revision++, body.toString(), 200);
        ObjectNode conflict = JSON.createObjectNode().put("username", "editor_01")
                .put("current", "").put("replacement", token() + "X3");
        write(ADMIN_TOKEN, "PUT", "/password", revision, conflict.toString(), 409);
        api(passwordLogin("", "editor_01", temp), 422);
        body.put("tenantId", "").put("password", temp).put("replacement", replacement);
        var login = send(loginRequest(null).POST(HttpRequest.BodyPublishers.ofString(body.toString())), 200);
        var member = payload(login, 200);
        assertThat(member.path("usernames").isEmpty()).isTrue();
        assertThat(member.path("admin").asBoolean()).isFalse();
        var active = login.headers().firstValue(SESSION).orElseThrow();
        api(passwordLogin("", "editor_01", temp), 401);
        api(request(API).header(SESSION, active), 200);
        var updated = api(authenticated("", ADMIN_TOKEN), 200);
        assertThat(updated.path("usernames").path(EDITOR.toString()).asText()).isEqualTo("editor_01");
        write(ADMIN_TOKEN, "PUT", "/users/" + EDITOR, updated.path("revision").asInt(), editor(false), 200);
        api(request(API).header(SESSION, active), 401);
        api(passwordLogin("", "editor_01", replacement), 401);
    }

    private String origin() {
        return "http://127.0.0.1:" + port;
    }

    private HttpRequest.Builder request(String path) {
        return HttpRequest.newBuilder(URI.create(origin() + path)).timeout(Duration.ofSeconds(10));
    }

    private HttpRequest.Builder authenticated(String suffix, String token) {
        var builder = request(API + suffix).header("Authorization", "Bearer " + token);
        if (sessions.containsKey(token)) {
            builder.header(SESSION, sessions.get(token));
        }
        return builder;
    }

    private HttpRequest.Builder loginRequest(String token) {
        var builder = request(API + "/login").header("Origin", origin()).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("{}"));
        if (token != null) {
            builder.header("Authorization", "Bearer " + token);
        }
        return builder;
    }

    private JsonNode login(String token) throws IOException, InterruptedException {
        var response = send(loginRequest(token), 200);
        assertThat(response.headers().allValues(SESSION).size()).isOne();
        String secret = response.headers().firstValue(SESSION).orElseThrow();
        assertThat(secret.matches("[A-Za-z0-9_-]{43}")).isTrue();
        assertThat(response.body().contains(secret)).isFalse();
        sessions.put(token, secret);
        return payload(response, 200);
    }

    private static String currentId(JsonNode view) {
        var online = view.at("/monitor/sessions");
        assertThat(online).filteredOn(row -> row.path("current").booleanValue()).hasSize(1);
        for (JsonNode row : online) {
            if (row.path("current").booleanValue()) {
                return ProtocolJson.uuid(row.path("publicId").textValue()).toString();
            }
        }
        throw new AssertionError("缺少本次登录的在线记录");
    }

    private JsonNode write(String token, String method, String path, int revision, String body, int status)
            throws IOException, InterruptedException {
        var builder = authenticated(path, token).header("Origin", origin()).header("If-Match", "\"" + revision + "\"");
        if (body != null) {
            builder.header("Content-Type", "application/json");
        }
        builder.method(method, body == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofString(body));
        var data = api(builder, status);
        if (status == 200) {
            assertThat(data.path("revision").intValue()).isEqualTo(revision + 1);
        }
        return data;
    }

    private static JsonNode api(HttpRequest.Builder request, int status) throws IOException, InterruptedException {
        var response = send(request, status);
        assertThat(response.headers().allValues(SESSION).isEmpty()).isTrue();
        return payload(response, status);
    }

    private static JsonNode payload(HttpResponse<String> response, int status) throws IOException {
        assertThat(response.headers().firstValue("Cache-Control")).contains("no-store");
        var envelope = JSON.readTree(response.body());
        assertThat(ProtocolJson.uuid(envelope.path("traceId").textValue())).isNotNull();
        if (status == 200) {
            assertThat(envelope.path("code").textValue()).isEqualTo("OK");
            assertThat(envelope.path("data").isObject()).isTrue();
        } else {
            assertThat(envelope.path("code").textValue()).isNotBlank().isNotEqualTo("OK");
            assertThat(envelope.path("data").isNull()).isTrue();
        }
        return envelope.path("data");
    }

    private static HttpResponse<String> send(HttpRequest.Builder request, int status) throws IOException, InterruptedException {
        HttpRequest outgoing = request.build();
        var response = CLIENT.send(outgoing, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        assertThat(response.statusCode()).isEqualTo(status);
        assertThat(response.headers().firstValue("Authorization").isEmpty()).isTrue();
        assertThat(response.headers().firstValue("Set-Cookie").isEmpty()).isTrue();
        // 凭据比较只断言布尔结果，避免失败消息打印临时凭据。
        for (String credential : List.of(ADMIN_TOKEN, EDITOR_TOKEN, SYSTEM_TOKEN,
                MOBILE_TOKEN, TERMINAL_TOKEN, ADMIN_DELEGATION, EDITOR_DELEGATION)) {
            checkNotEchoed(response, credential);
        }
        for (String secret : outgoing.headers().allValues(SESSION)) {
            checkNotEchoed(response, secret);
        }
        for (String name : List.of("X-App-Key", "X-App-Secret")) {
            for (String value : outgoing.headers().allValues(name)) {
                checkNotEchoed(response, value);
            }
        }
        return response;
    }

    private static void checkNotEchoed(HttpResponse<String> response, String credential) {
        assertThat(response.body().contains(credential)).isFalse();
        assertThat(response.headers().map().values().stream().flatMap(List::stream)
                .anyMatch(value -> value.contains(credential))).isFalse();
    }

    private static String editor(boolean enabled) {
        return """
                {"id":"%s","name":"字典编辑员","departmentId":"","roleIds":["editor"],"enabled":%s}
                """.formatted(EDITOR, enabled);
    }

    private static Map<String, ?> identity(UUID subject, String browserToken, String delegation, Instant now) {
        return Map.of("subject", subject, "browser", credential(browserToken, "kb-bff", now),
                "delegation", credential(delegation, "kb-python", now));
    }

    private static Map<String, ?> credential(String token, String audience, Instant now) {
        return Map.of("token", token, "audience", audience, "active", true, "purpose", "kb-local-development",
                "notBefore", now.minusSeconds(60).toString(), "expiresAt", now.plusSeconds(1800).toString());
    }

    private static String token() {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
