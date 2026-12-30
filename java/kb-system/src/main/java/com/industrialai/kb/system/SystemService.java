package com.industrialai.kb.system;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.time.Clock;
import java.time.Instant;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.industrialai.kb.common.exception.AccessFailure;
import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.common.security.DevAccess.WebBinding;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemPolicy.View;
import com.industrialai.kb.system.SystemState.Item;
import com.industrialai.kb.system.WorkspaceDirectory.Space;

/**
 * 单实例本机管理事务。序列化读写权限判断、版本比较和磁盘提交。
 * 进程间互斥由私有目录内的文件锁提供，不允许用手工修改文件绕过版本检查。
 */
public final class SystemService {

    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_MISSING_CREATOR_PROPERTIES)
            .enable(DeserializationFeature.FAIL_ON_NULL_CREATOR_PROPERTIES)
            .enable(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES);

    private final LocalSystemStore store;
    private final String owner;
    private SystemState state;
    private final Clock clock;
    private final AccountGuard guard = new AccountGuard();
    private final LoginChallenge challenges = new LoginChallenge();
    private final UploadCenter uploads;
    private WorkspaceDirectory directory;
    private byte[] persisted;

    public SystemService(LocalSystemStore store, UUID administrator) {
        this(store, administrator, Clock.systemUTC());
    }

    SystemService(LocalSystemStore store, UUID administrator, Clock clock) {
        this.clock = clock;
        uploads = new UploadCenter(clock);
        this.store = store;
        owner = administrator.toString();
        try {
            persisted = store.read();
            if (persisted == null) {
                state = SystemState.initial(owner);
                persisted = JSON.writeValueAsBytes(state);
                store.write(persisted);
            } else {
                JsonNode input = ProtocolJson.readWithFileContent(new ByteArrayInputStream(persisted), persisted.length);
                state = parse(SystemChanges.upgrade(input, owner), SystemState.class);
            }
            directory = new WorkspaceDirectory(state, owner, clock, null);
            directory.activate(null, clock.instant());
        } catch (IOException | RuntimeException invalid) {
            throw new IllegalStateException("本机管理数据无法初始化，请核对文件、权限和管理主体");
        }
    }

    synchronized UploadCenter uploads() {
        return uploads;
    }

    synchronized LoginChallenge.View captcha() {
        return challenges.create(state.accounts().policy().captcha(), clock.instant());
    }

    /** 仅在登录时按租户编码与登录名定位主体，不从后续请求接受自报的租户或身份。 */
    synchronized WebBinding identify(JsonNode input, DevAccess access) {
        checkStorage();
        var platform = monitor();
        platform.beforeLogin();
        if (!input.has("username") && !input.has("tenantId")) {
            throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
        }
        validateLogin(input, true);
        Instant now = clock.instant();
        verifyCaptcha(input, now);
        String tenant = input.path("tenantId").textValue();
        String username = input.path("username").textValue();
        String password = input.path("password").textValue();
        if (tenant == null || username == null || password == null || password.isEmpty()) {
            throw new SystemFailure(400, "BAD_REQUEST", "请输入账号、密码与所属空间");
        }
        Space space = directory.space(tenant);
        if (space != null && space.active(now)) {
            for (var item : space.state().accounts().usernames().entrySet()) {
                if (item.getValue().equals(username) && space.policy().accessible(item.getKey())) {
                    return access.webBinding(UUID.fromString(item.getKey()));
                }
            }
        }
        AccountGuard.unknown(password);
        throw invalidLogin();
    }

    private static void validateLogin(JsonNode input, boolean account) {
        for (var field : input.properties()) {
            String name = field.getKey();
            boolean identifier = account && (name.equals("username") || name.equals("tenantId"));
            if (!identifier && !List.of("password", "replacement", "captchaId", "captcha").contains(name)
                    || !field.getValue().isTextual() || field.getValue().textValue().length() > 128) {
                throw new SystemFailure(400, "BAD_REQUEST", "登录字段无效");
            }
        }
    }

    private void verifyCaptcha(JsonNode input, Instant now) {
        if (state.accounts().policy().captcha()) {
            challenges.verify(input.path("captchaId").asText(), input.path("captcha").asText(), now);
        }
    }

    static SystemFailure invalidLogin() {
        return new SystemFailure(401, "UNAUTHENTICATED", "请检查所属空间、登录账号和密码");
    }

    synchronized WebBinding accountSession(String secret, boolean refreshing) {
        for (Space space : directory.all()) {
            WebBinding binding = space.monitor().binding(secret, refreshing);
            if (binding != null) {
                return binding;
            }
        }
        return null;
    }

    /** 图形校验在平台层生效。只有完成主体鉴权之后才检查本空间的附加密码。 */
    synchronized View authenticate(UUID subject, String client, JsonNode input) {
        return authenticate(subject, client, input, false);
    }

    synchronized View authenticate(UUID subject, String client, JsonNode input, boolean account) {
        checkStorage();
        String actor = subject.toString();
        Instant now = clock.instant();
        Space space = directory.require(actor, now);
        if (!ClientPolicy.find(space.state().clients(), client).enabled()) {
            throw SystemFailure.denied();
        }
        if (!account) {
            validateLogin(input, false);
            verifyCaptcha(input, now);
        }
        var accounts = space.state().accounts();
        var entry = accounts.entries().get(actor);
        String password = input.path("password").asText("");
        String replacement = input.path("replacement").asText("");
        guard.check(actor, now);
        try {
            AccountGuard.verify(accounts, actor, password);
        } catch (SystemFailure failed) {
            if (!password.isEmpty()) {
                guard.failure(actor, accounts.policy(), now);
            }
            throw account ? invalidLogin() : failed;
        }
        guard.clear(actor);
        if (entry != null && entry.expired(accounts.policy(), now)) {
            if (replacement.isEmpty()) {
                throw new SystemFailure(422, "PASSWORD_EXPIRED", "临时密码或密码已到期，请同时填写新密码");
            }
            return change(subject, space.state().revision(), "PUT", "password", null,
                    JSON.valueToTree(new AccountGuard.Password(password, replacement)));
        }
        if (!replacement.isEmpty()) {
            throw SystemFailure.invalid("请登录后在个人中心修改密码");
        }
        return space.view(actor, now);
    }

    synchronized void checkPasswordExpiry(UUID subject) {
        String actor = subject.toString();
        Instant now = clock.instant();
        Space space = directory.require(actor, now);
        var accounts = space.state().accounts();
        var entry = accounts.entries().get(actor);
        if (entry != null && entry.expired(accounts.policy(), now)) {
            space.monitor().revoke(actor);
            throw new SystemFailure(401, "PASSWORD_EXPIRED", "本机密码已到期，请重新登录并修改");
        }
    }

    synchronized SessionMonitor monitor() {
        return directory.platform().monitor();
    }

    synchronized SessionMonitor monitor(UUID subject) {
        Space space = directory.find(subject.toString());
        return space == null ? monitor() : space.monitor();
    }

    synchronized SessionMonitor applicationMonitor(String key) {
        Space space = directory.application(key);
        return space == null ? monitor() : space.monitor();
    }

    synchronized boolean accessible(UUID subject) {
        Space space = directory.find(subject.toString());
        return space != null && space.active(clock.instant()) && space.policy().accessible(subject.toString());
    }

    synchronized FileCenter.Download download(UUID subject, String id) {
        checkStorage();
        Instant now = clock.instant();
        Space space = directory.require(subject.toString(), now);
        if (!space.permits("files", now)) {
            throw SystemFailure.denied();
        }
        return FileCenter.download(space.state().files(), subject.toString(), id);
    }

    synchronized View read(UUID subject) {
        checkStorage();
        Instant now = clock.instant();
        return directory.require(subject.toString(), now).view(subject.toString(), now);
    }

    /** 下拉框只获得已启用的选项。停用字典与不存在的字典都返回未找到。 */
    synchronized Options options(UUID subject, String id) {
        View view = read(subject);
        if (view.tenant() != null && !view.tenant().allows("dictionaries")
                || !view.admin() && view.menus().stream().noneMatch(menu -> "dictionaries".equals(menu.target()))) {
            throw SystemFailure.denied();
        }
        return new Options(view.revision(), enabledOptions(directory.find(subject.toString()).state(), id));
    }

    private static List<Option> enabledOptions(SystemState state, String id) {
        var dictionary = state.dictionaries().stream().filter(row -> row.enabled() && row.id().equals(id))
                .findFirst().orElseThrow(SystemFailure::missing);
        return dictionary.items().stream().filter(Item::enabled)
                .sorted(Comparator.comparingInt(Item::sort).thenComparing(Item::value))
                .map(item -> new Option(item.label(), item.value())).toList();
    }

    /** 应用身份只返回授权的有效字典值或本机状态，不获得管理员快照、用户权限或配置版本。 */
    synchronized Object open(String accessKey, String secretKey, String dictionaryId) {
        checkStorage();
        Instant now = clock.instant();
        Space space = directory.application(accessKey);
        if (space == null || !space.permits("applications", now)) {
            throw ApplicationCenter.unauthenticated();
        }
        ApplicationCenter.authorize(space.state(), accessKey, secretKey, dictionaryId, now);
        if (dictionaryId != null && !space.permits("dictionaries", now)) {
            throw SystemFailure.denied();
        }
        return dictionaryId == null ? Map.of("status", "UP") : Map.of("items", enabledOptions(space.state(), dictionaryId));
    }

    synchronized Object generate(UUID actor, String id, boolean archive) {
        checkStorage();
        Instant now = clock.instant();
        Space space = directory.require(actor.toString(), now);
        if (!space.state().owner().equals(actor.toString()) || !space.permits("generator", now)) {
            throw SystemFailure.denied();
        }
        var generator = space.state().generator();
        return archive ? CodeGenerator.archive(generator, id) : CodeGenerator.preview(generator, id);
    }

    record Options(int revision, List<Option> items) {
    }

    record Option(String label, String value) {
    }

    record Change(View view, ApplicationCenter.Issued issued) {
        @Override
        public String toString() {
            return "Change[redacted]";
        }
    }

    View change(UUID subject, int expected, String method, String section, String id, JsonNode input) {
        return commit(subject, expected, method, section, id, input).view();
    }

    synchronized Change commit(UUID subject, int expected, String method, String section, String id, JsonNode input) {
        checkStorage();
        String actor = subject.toString();
        Instant now = clock.instant();
        Space space = directory.require(actor, now);
        View current = space.view(actor, now);
        SystemChanges.authorize(current, section);
        String action = RoleAccess.action(section, method);
        if (!current.admin() && !action.isEmpty() && !current.actions().contains(action)) {
            throw SystemFailure.denied();
        }
        if (current.revision() != expected) {
            throw new SystemFailure(412, "REVISION_CONFLICT", "数据已更新，请刷新后重新核对");
        }

        if (space.tenant() != null && "security".equals(section) && "PUT".equals(method)) {
            // 租户请求严格限制为三项会话设置，不能提交平台的失败阈值和锁定时长。
            input = JSON.valueToTree(parse(input, SessionMonitor.TenantSettings.class).policy());
        }
        if ("password".equals(section)) {
            guard.check(actor, now);
        }
        SystemChanges.Candidate candidate;
        try {
            candidate = SystemChanges.apply(space.state(), actor, method, section, id, input, now);
        } catch (SystemFailure failure) {
            if ("PASSWORD_INVALID".equals(failure.code)) {
                guard.failure(actor, space.state().accounts().policy(), now);
            }
            throw failure;
        }
        SystemState local = parse(candidate.tree(), SystemState.class);
        if (space.tenant() != null && local.accounts().policy().captcha()) {
            throw SystemFailure.denied();
        }
        space.policy().checkTargets(local);
        SystemState next = local;
        if (space.tenant() != null) {
            // 租户只能替换自身空间。平台只看到成员计数，计数变化时才推进平台视图版本。
            next = state.withTenancy(state.tenancy().withSpace(space.id(), local));
            if (space.state().users().size() != local.users().size()) {
                next = next.withRevision(Math.incrementExact(state.revision()));
            }
        }
        WorkspaceDirectory checked = new WorkspaceDirectory(next, owner, clock, directory);
        View view = checked.require(actor, now).view(actor, now);
        persist(next, checked);
        if ("password".equals(section) || "resets".equals(section)) {
            String target = "password".equals(section) ? actor : id;
            space.monitor().revoke(target);
            guard.clear(target);
        } else if ("users".equals(section) && "DELETE".equals(method)) {
            guard.clear(id);
        } else if ("accountPolicy".equals(section) && space.tenant() == null) {
            challenges.clear();
        }
        // 一次性密钥仅随写入成功的这次响应交付，快照和普通读取都不持有明文。
        return new Change(view, candidate.issued());
    }

    /** 任务只在同一事务内读取当前状态并计算统计，整批进度与日志原子落盘。 */
    synchronized void tick(Instant now) {
        uploads.evict(now);
        SystemState next = state;
        for (Space space : directory.all()) {
            var local = space.state();
            if (local.tasks().jobs().isEmpty() || !space.permits("tasks", now)) {
                continue;
            }
            var progress = TaskCenter.tick(local, now);
            if (progress != local.tasks()) {
                next = space.tenant() == null ? next.withTaskProgress(progress)
                        : next.withTenancy(next.tenancy().withSpace(space.id(), local.withTaskProgress(progress)));
            }
        }
        if (next != state) {
            checkStorage();
            persist(next, new WorkspaceDirectory(next, owner, clock, directory));
        }
    }

    private void persist(SystemState next, WorkspaceDirectory checked) {
        byte[] bytes;
        try {
            bytes = JSON.writeValueAsBytes(next);
            // 每个有任务的空间都需要日志滚动余量，已占用的日志字节不重复计算。
            long projected = bytes.length;
            for (Space space : checked.all()) {
                var tasks = space.state().tasks();
                if (!tasks.jobs().isEmpty()) {
                    projected += Math.max(0, 800 * 1024 - JSON.writeValueAsBytes(tasks.logs()).length);
                }
            }
            if (projected > LocalSystemStore.LIMIT && projected > bytes.length) {
                throw SystemFailure.invalid("每个有任务的空间需为日志预留 800 KiB，请释放文件或配置空间");
            }
        } catch (IOException failed) {
            throw new IllegalStateException("管理数据序列化失败");
        }
        if (bytes.length > LocalSystemStore.LIMIT) {
            throw SystemFailure.invalid("本机管理数据超过 4 MiB 容量上限");
        }
        store.write(bytes);
        // 落盘成功后再收回会话。若先收回再遇到写入失败，现有账号会被错误挤下线。
        checked.activate(directory, clock.instant());
        state = next;
        directory = checked;
        persisted = bytes;
    }

    private void checkStorage() {
        if (!Arrays.equals(store.read(), persisted)) {
            throw new IllegalStateException("管理文件在服务外被修改，已停止读写");
        }
    }

    /** 用类型化结果回比原始树，拒绝 Jackson 的字符串转数值、浮点截断和默认值补齐。 */
    static <T> T parse(JsonNode tree, Class<T> type) {
        try {
            T result = JSON.treeToValue(tree, type);
            if (result != null && tree.equals(JSON.valueToTree(result))) {
                return result;
            }
        } catch (IOException | IllegalArgumentException malformed) {
            // 保持固定错误，不能返回 Jackson 的输入片段。
        }
        throw SystemFailure.invalid("请核对必填字段、数据类型及多余字段");
    }
}
