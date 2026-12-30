package com.industrialai.kb.system;

import java.lang.reflect.ParameterizedType;
import java.lang.reflect.Type;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

/**
 * 描述对外可调用的管理路径。控制器按 section 分派多种请求，故逐项列出允许的路径和表单。
 * 只从显式选定的入参类型推导字段，不扫描内部状态、运行快照、用户或配置实例。
 */
final class SystemOpenApi {
    private static final String ROOT = "/api/v1/system";
    private static final String AUTH = "登录与会话";
    private static final String TENANT = "租户与套餐";
    private static final String ORG = "组织与权限";
    private static final String ACCOUNT = "个人中心与安全";
    private static final String SITE = "站点与字典";
    private static final String MESSAGE = "公告与消息";
    private static final String FILE = "文件与存储";
    private static final String CHANNEL = "通信与日志";
    private static final String DEV = "应用、调度与代码生成";
    private static final String OPEN = "应用只读接口";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Map<String, Object> STRING = Map.of("type", "string");
    private static final Map<String, Object> NUMBER = Map.of("type", "integer");
    private static final Map<String, Object> BOOLEAN = Map.of("type", "boolean");
    private static final Map<String, Object> SECRET = Map.of("type", "string", "format", "password", "writeOnly", true);
    private final ObjectNode paths = JSON.createObjectNode();
    private final ObjectNode schemas = JSON.createObjectNode();

    private SystemOpenApi() {
    }

    static ObjectNode describe() {
        var spec = new SystemOpenApi();
        spec.authentication();
        spec.organization();
        spec.content();
        spec.services();
        var auth = obj("Session", key("X-System-Session", "登录响应头中的会话令牌，每次刷新后请更新。"),
                "Refresh", key("X-System-Refresh", "仅用于刷新，成功后立即轮换。"),
                "Bearer", obj("type", "http", "scheme", "bearer", "description", "仅登记凭据模式填写本机浏览器凭据。"),
                "AppKey", key("X-App-Key", "应用访问标识"), "AppSecret", key("X-App-Secret", "应用密钥"));
        var info = obj("title", "工业知识库 · 管理后台", "version", "1.0",
                "description", """
                        先在新版后台用登记凭据初始化管理密码。在登录接口选择平台或租户示例，填写账号和密码，按需传入图形验证码。
                        登录后在 **Authorize** 中填写响应头对应的 Session 和 Refresh。登记凭据模式还需填写 Bearer。
                        切换到账号模式前请清除 Bearer。刷新成功后更新两个令牌。调试仅限本机虚构数据，请勿分享包含凭据的请求或响应。

                        用户、权限、租户、在线会话和各项配置统一从 GET /api/v1/system 的授权快照读取。写入使用最新 ETag，
                        版本冲突时先重新读取。实际请求会修改当前本机实例。""");
        return obj("openapi", "3.0.3", "info", info, "servers", List.of(obj("url", "/")),
                "security", access("Session"), "paths", spec.paths,
                "components", obj("securitySchemes", auth, "schemas", spec.schemas,
                        "responses", obj("Failure", response("请求失败，按 code 判断原因。", null))));
    }

    private void authentication() {
        var challenge = form("enabled", BOOLEAN, "id", STRING, "png", obj("type", "string", "format", "byte"));
        schemas.set("Captcha", challenge);
        var captcha = get(AUTH, "/captcha", "获取图形验证码", ref("Captcha"));
        captcha.putArray("security");
        captcha.put("description", "无需登录。未开启时 enabled 为 false。启用时 id 与 Base64 PNG 成对返回，两分钟内仅能验证一次。");

        var username = obj("type", "string", "pattern", "^[a-z][a-z0-9._-]{2,31}$",
                "description", "登录账号须在当前空间内唯一。admin 仅供空间管理员使用。");
        var account = form("tenantId", obj("type", "string", "description", "平台填空串，租户填租户编码。"),
                "username", username, "password", SECRET);
        var token = form();
        for (var login : List.of(account, token)) {
            var fields = login.withObject("/properties");
            fields.set("captchaId", obj("type", "string", "description", "图形验证码编号"));
            fields.set("captcha", obj("type", "string", "description", "图中五位数字"));
            fields.set("replacement", obj("type", "string", "format", "password", "writeOnly", true,
                    "description", "临时密码或过期密码登录时填写新密码。"));
        }
        token.withObject("/properties").set("password", JSON.valueToTree(SECRET));
        schemas.set("AccountLogin", account);
        schemas.set("CredentialLogin", token);
        var accountView = shape(AccountGuard.View.class);
        accountView.withObject("/properties/policy").put("nullable", true);
        schemas.set("Snapshot", obj("type", "object", "description", "仅返回当前权限允许的数据。平台没有租户归属。",
                "properties", obj("revision", NUMBER, "admin", BOOLEAN, "displayName", STRING, "account", accountView,
                        "writable", array(STRING), "usernames", obj("type", "object", "additionalProperties", STRING),
                        "tenant", shape(SystemPolicy.TenantScope.class).put("nullable", true),
                        "tenancy", obj("type", "object", "nullable", true, "properties", obj(
                                "plans", array(shape(TenantCenter.Plan.class)), "tenants", array(shape(TenantCenter.TenantView.class)))),
                        "users", array(shape(SystemState.User.class)), "roles", array(shape(SystemState.Role.class)))));
        var login = route(AUTH, "post", "/login", "平台或租户登录", ref("Snapshot"));
        login.put("description", "账号密码与登记凭据是两种独立模式。收到 PASSWORD_EXPIRED 时，重新获取验证码并同时提交原密码及 replacement。");
        login.set("security", JSON.valueToTree(List.of(obj("Bearer", List.of()), obj())));
        var errors = login.withObject("/responses");
        errors.set("400", response("登录字段无效或同时提交了多种身份。", null));
        errors.set("401", response("UNAUTHENTICATED 或 PASSWORD_INVALID，请核对空间、凭据和密码。", null));
        errors.set("422", response("CAPTCHA_REQUIRED 需重新获取验证码。PASSWORD_EXPIRED 需同时提交新密码。", null));
        errors.set("429", response("登录暂时受限或在线会话已满，请稍后再试。", null));
        var body = request(login, oneOf(ref("AccountLogin"), ref("CredentialLogin")));
        body.set("examples", obj(
                "platform", obj("summary", "平台账号", "value", obj("tenantId", "", "username", "admin", "password", "")),
                "tenant", obj("summary", "租户账号", "value", obj("tenantId", "plant", "username", "admin", "password", "")),
                "captcha", obj("summary", "账号与图形验证码", "value",
                        obj("tenantId", "", "username", "admin", "password", "", "captchaId", "", "captcha", "")),
                "credential", obj("summary", "登记凭据，在 Authorize 填写 Bearer", "value", obj())));
        var refresh = route(AUTH, "post", "/refresh", "轮换会话与刷新令牌", ref("Snapshot"));
        refresh.set("security", JSON.valueToTree(access("Refresh")));
        request(refresh, form()).set("example", obj());
        for (var path : List.of(login, refresh)) {
            var headers = path.withObject("/responses/200/headers");
            headers.set("X-System-Session", obj("schema", STRING, "description", "新会话令牌"));
            headers.set("X-System-Refresh", obj("schema", STRING, "description", "新刷新令牌"));
        }
        get(AUTH, "", "读取当前可见的管理快照和版本", ref("Snapshot"));
        route(AUTH, "delete", "/logout", "退出当前会话", null);
        route(AUTH, "delete", "/online/{publicId}", "强制其他会话下线", ref("Snapshot"));

        var password = form("current", SECRET, "replacement", SECRET);
        var reset = form("replacement", SECRET);
        for (var schema : List.of(password, reset)) {
            schema.withObject("/properties").set("username", username);
        }
        write(ACCOUNT, "put", "/password", "设置本人密码和可选登录账号，首次设置 current 为空", password);
        write(ACCOUNT, "put", "/resets/{userId}", "管理员重置成员临时密码", reset);
        singleton(ACCOUNT, "/profile", "个人资料", shape(SystemState.Profile.class));
        singleton(ACCOUNT, "/avatar", "本人头像", image());
        singleton(ACCOUNT, "/accountPolicy", "密码策略和图形校验", shape(AccountGuard.Policy.class));
        singleton(ACCOUNT, "/security", "登录安全策略",
                oneOf(shape(SessionMonitor.Policy.class), shape(SessionMonitor.TenantSettings.class)));
        singleton(ACCOUNT, "/clients/{id}", "客户端会话策略", shape(ClientPolicy.class));
    }

    private void organization() {
        collection(TENANT, "/tenants", "租户", shape(TenantCenter.Tenant.class));
        collection(TENANT, "/plans", "租户套餐", shape(TenantCenter.Plan.class));
        collection(ORG, "/users", "用户", shape(SystemState.User.class));
        var role = shape(SystemState.Role.class);
        role.withObject("/properties").set("access", shape(RoleAccess.Rule.class));
        collection(ORG, "/roles", "角色", role);
        collection(ORG, "/departments", "部门", shape(SystemState.Department.class));
        collection(ORG, "/menus", "菜单", shape(SystemState.Menu.class));
        write(ORG, "post", "/imports/users", "批量新增用户", form("rows", array(shape(SystemState.User.class))));
        write(ORG, "post", "/imports/departments", "批量新增部门", form("rows", array(shape(SystemState.Department.class))));
        write(ORG, "post", "/grants/{roleId}", "分配或移除角色", form("userIds", array(STRING), "assign", BOOLEAN));
        collection(SITE, "/dictionaries", "字典", shape(SystemState.Dictionary.class));
        get(SITE, "/dictionaries/{id}/options", "读取启用的字典选项", null);
        singleton(SITE, "/settings", "站点参数", shape(SystemState.Settings.class));
        singleton(SITE, "/branding", "站点外观", shape(SystemState.Branding.class));
        singleton(SITE, "/brandImages/logo", "站点标志", image());
        singleton(SITE, "/brandImages/favicon", "浏览器图标", image());
    }

    private void content() {
        collection(MESSAGE, "/notices", "公告", shape(NoticeCenter.Form.class));
        write(MESSAGE, "put", "/inbox", "全部标记已读", form());
        write(MESSAGE, "put", "/inbox/{id}", "标记消息已读", form());
        write(MESSAGE, "delete", "/inbox/{id}", "删除本人消息", null);

        singleton(FILE, "/storage", "本机存储策略", shape(SystemState.Storage.class));
        singleton(FILE, "/objectStore", "S3 兼容参数", shape(ObjectStoreProfile.class));
        write(FILE, "post", "/files", "新建目录或上传文件",
                form("parentId", STRING, "name", STRING, "folder", BOOLEAN, "content", STRING));
        write(FILE, "put", "/files/{id}", "重命名、恢复或彻底删除",
                oneOf(form("action", choice("rename"), "name", STRING), form("action", choice("restore")),
                        form("action", choice("purge"), "confirmName", STRING)));
        write(FILE, "delete", "/files/{id}", "移至回收站", null);
        get(FILE, "/files/{id}/content", "读取本人文件和预览类型", null);
        write(FILE, "post", "/uploads", "初始化分片暂存",
                form("parentId", STRING, "name", STRING, "size", NUMBER, "sha256", STRING));
        get(FILE, "/uploads/{id}", "查询分片进度", shape(UploadCenter.Progress.class));
        write(FILE, "put", "/uploads/{id}", "上传零基序号分片或合并",
                oneOf(form("action", choice("part"), "index", NUMBER, "content", STRING),
                        form("action", choice("complete"))));
        write(FILE, "delete", "/uploads/{id}", "取消分片上传", null);
    }

    private void services() {
        var channel = form("action", choice("enable", "disable", "default"));
        collection(CHANNEL, "/sms", "短信配置", shape(ChannelCenter.Sms.class, "id"), channel);
        collection(CHANNEL, "/mail", "邮件配置", shape(ChannelCenter.Mail.class, "id"), channel);
        var row = shape(SmsLogCenter.Entry.class, "id", "source");
        write(CHANNEL, "post", "/smsLogs", "导入脱敏短信记录或按编号批量删除",
                oneOf(form("rows", array(row)), form("deleteIds", array(STRING))));
        write(CHANNEL, "delete", "/smsLogs/{id}", "删除一条短信记录", null);
        collection(DEV, "/applications", "应用",
                shape(ApplicationCenter.Item.class, "id", "accessKey", "createdAt", "rotatedAt"),
                form("action", choice("rotate")));
        var task = form("name", STRING, "handler", choice("inventory", "storage", "audit"),
                "schedule", choice("fixed", "cron"), "expression", STRING, "enabled", BOOLEAN);
        var edit = task.deepCopy();
        edit.withObject("/properties").set("action", choice("edit"));
        edit.withArray("/required").add("action");
        write(DEV, "post", "/tasks", "新建任务", task);
        write(DEV, "put", "/tasks/{id}", "编辑、启停、执行任务或停止和重试批次",
                oneOf(edit, form("action", choice("enable", "disable", "run")),
                        form("action", choice("stop", "retry"), "logId", STRING)));
        write(DEV, "delete", "/tasks/{id}", "删除任务", null);
        collection(DEV, "/generator", "生成方案", shape(CodeGenerator.Plan.class, "id"));
        get(DEV, "/generator/{id}/preview", "预览代码", null);
        get(DEV, "/generator/{id}/archive", "获取 ZIP 名称和 Base64 内容", null);
        for (var operation : List.of(get(OPEN, "/open/status", "读取应用状态", null),
                get(OPEN, "/open/dictionaries/{id}/options", "读取应用获准的字典选项", null))) {
            operation.putArray("security").add(obj("AppKey", List.of(), "AppSecret", List.of()));
        }
    }

    private void singleton(String tag, String path, String label, ObjectNode body) {
        write(tag, "put", path, "保存" + label, body);
        write(tag, "delete", path, "清除或重置" + label, null);
    }

    private void collection(String tag, String path, String label, ObjectNode body, ObjectNode... action) {
        var name = Character.toUpperCase(path.charAt(1)) + path.substring(2) + "Form";
        schemas.set(name, body);
        write(tag, "post", path, "新增" + label, ref(name));
        write(tag, "put", path + "/{id}", "更新" + label, action.length == 0 ? ref(name) : oneOf(ref(name), action[0]));
        write(tag, "delete", path + "/{id}", "删除" + label, null);
    }

    private ObjectNode get(String tag, String path, String summary, ObjectNode result) {
        return route(tag, "get", path, summary, result);
    }

    private void write(String tag, String method, String path, String summary, ObjectNode body) {
        var operation = route(tag, method, path, summary, null);
        operation.withArray("/parameters").add(obj("in", "header", "name", "If-Match", "required", true,
                "description", "最近一次读取的 ETag，保留双引号。", "schema", STRING, "example", "\"1\""));
        if (body != null) {
            request(operation, body);
        }
    }

    private ObjectNode route(String tag, String method, String path, String summary, ObjectNode result) {
        String operationId = method + (path.isEmpty() ? "_snapshot" : path.replace("/", "_").replaceAll("[{}]", ""));
        var success = response("操作成功", result);
        if (path.isEmpty() || "/login".equals(path) || "/refresh".equals(path)) {
            success.set("headers", obj("ETag", obj("schema", STRING, "description", "本次快照的强版本号")));
        }
        var operation = obj("tags", List.of(tag), "operationId", operationId, "summary", summary,
                "responses", obj("200", success, "default", obj("$ref", "#/components/responses/Failure")));
        if (path.contains("{")) {
            String parameter = path.substring(path.indexOf('{') + 1, path.indexOf('}'));
            operation.putArray("parameters").add(obj("in", "path", "name", parameter, "required", true,
                    "description", "使用快照或相关接口返回的标识。", "schema", STRING));
        }
        String key = ROOT + path;
        ObjectNode methods = paths.has(key) ? (ObjectNode) paths.get(key) : paths.putObject(key);
        methods.set(method, operation);
        return operation;
    }

    private static ObjectNode request(ObjectNode operation, ObjectNode schema) {
        var content = obj("schema", schema);
        operation.set("requestBody", obj("required", true, "content", obj("application/json", content)));
        return content;
    }

    private static ObjectNode response(String description, ObjectNode result) {
        var fields = obj("code", STRING, "message", STRING, "traceId", obj("type", "string", "format", "uuid"),
                "data", result == null ? obj("type", "object", "nullable", true) : result);
        return obj("description", description, "content", obj("application/json",
                obj("schema", obj("type", "object", "properties", fields))));
    }

    private static List<ObjectNode> access(String token) {
        return List.of(obj(token, List.of(), "Bearer", List.of()), obj(token, List.of()));
    }

    private static ObjectNode key(String name, String description) {
        return obj("type", "apiKey", "in", "header", "name", name, "description", description);
    }

    private static ObjectNode ref(String name) {
        return obj("$ref", "#/components/schemas/" + name);
    }

    private static ObjectNode oneOf(ObjectNode... options) {
        return obj("oneOf", Arrays.asList(options));
    }

    private static ObjectNode image() {
        return form("content", obj("type", "string", "format", "byte", "description", "裁剪后的 PNG 字节"));
    }

    private static ObjectNode choice(String... values) {
        return obj("type", "string", "enum", List.of(values));
    }

    private static ObjectNode array(Object items) {
        return obj("type", "array", "items", items);
    }

    /** 仅支持入参使用的基础类型和列表。表单改为映射或其他未知类型时要求显式补充说明。 */
    private static Object field(Type type) {
        if (type == String.class) {
            return STRING;
        }
        if (type == boolean.class) {
            return BOOLEAN;
        }
        if (type == int.class || type == Integer.class) {
            return NUMBER;
        }
        if (type instanceof ParameterizedType list && list.getRawType() == List.class) {
            return array(field(list.getActualTypeArguments()[0]));
        }
        if (type instanceof Class<?> clazz && clazz.isEnum()) {
            return obj("type", "string", "enum", clazz.getEnumConstants());
        }
        if (type instanceof Class<?> clazz && clazz.isRecord()) {
            return shape(clazz);
        }
        throw new IllegalArgumentException("接口说明缺少字段类型");
    }

    private static ObjectNode shape(Class<?> formType, String... ignored) {
        var omit = Set.of(ignored);
        var properties = JSON.createObjectNode();
        for (var component : formType.getRecordComponents()) {
            if (!omit.contains(component.getName())) {
                properties.set(component.getName(), JSON.valueToTree(field(component.getGenericType())));
            }
        }
        return required(properties);
    }

    private static ObjectNode form(Object... fields) {
        return required(obj(fields));
    }

    private static ObjectNode required(ObjectNode fields) {
        var schema = obj("type", "object", "properties", fields, "additionalProperties", false);
        if (!fields.isEmpty()) {
            ArrayNode names = schema.putArray("required");
            fields.properties().forEach(entry -> names.add(entry.getKey()));
        }
        return schema;
    }

    private static ObjectNode obj(Object... entries) {
        var object = JSON.createObjectNode();
        for (int i = 0; i < entries.length; i += 2) {
            Object value = entries[i + 1];
            object.set((String) entries[i], value instanceof ObjectNode node ? node : JSON.valueToTree(value));
        }
        return object;
    }
}
