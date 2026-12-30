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
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemPolicy.View;
import com.industrialai.kb.system.SystemState.Item;
import com.industrialai.kb.system.SystemState.User;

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
    private SystemPolicy policy;
    private byte[] persisted;
    private final SessionMonitor monitor = new SessionMonitor(Clock.systemUTC());

    public SystemService(LocalSystemStore store, UUID administrator) {
        this.store = store;
        owner = administrator.toString();
        try {
            persisted = store.read();
            if (persisted == null) {
                state = SystemState.initial(owner);
                policy = new SystemPolicy(state, owner);
                persisted = JSON.writeValueAsBytes(state);
                store.write(persisted);
            } else {
                JsonNode input = ProtocolJson.readWithFileContent(new ByteArrayInputStream(persisted), persisted.length);
                state = parse(SystemChanges.upgrade(input, owner), SystemState.class);
                policy = new SystemPolicy(state, owner);
            }
            monitor.configure(state.security());
        } catch (IOException | RuntimeException invalid) {
            throw new IllegalStateException("本机管理数据无法初始化，请核对文件、权限和管理主体");
        }
    }

    SessionMonitor monitor() {
        return monitor;
    }

    synchronized boolean accessible(UUID subject) {
        return policy.accessible(subject.toString());
    }

    synchronized FileCenter.Download download(UUID subject, String id) {
        checkStorage();
        if (!accessible(subject)) {
            throw SystemFailure.denied();
        }
        return FileCenter.download(state.files(), subject.toString(), id);
    }

    synchronized View read(UUID subject) {
        checkStorage();
        return policy.view(subject.toString());
    }

    /** 下拉框只获得已启用的选项。停用字典与不存在的字典都返回未找到。 */
    synchronized Options options(UUID subject, String id) {
        View view = read(subject);
        if (!view.admin() && view.menus().stream().noneMatch(menu -> "dictionaries".equals(menu.target()))) {
            throw SystemFailure.denied();
        }
        return new Options(view.revision(), enabledOptions(id));
    }

    private List<Option> enabledOptions(String id) {
        var dictionary = state.dictionaries().stream().filter(row -> row.enabled() && row.id().equals(id))
                .findFirst().orElseThrow(SystemFailure::missing);
        return dictionary.items().stream().filter(Item::enabled)
                .sorted(Comparator.comparingInt(Item::sort).thenComparing(Item::value))
                .map(item -> new Option(item.label(), item.value())).toList();
    }

    /** 应用身份只返回授权的有效字典值或本机状态，不获得管理员快照、用户权限或配置版本。 */
    synchronized Object open(String accessKey, String secretKey, String dictionaryId) {
        checkStorage();
        ApplicationCenter.authorize(state, accessKey, secretKey, dictionaryId, Instant.now());
        return dictionaryId == null ? Map.of("status", "UP") : Map.of("items", enabledOptions(dictionaryId));
    }

    synchronized Object generate(UUID actor, String id, boolean archive) {
        checkStorage();
        if (!owner.equals(actor.toString())) {
            throw SystemFailure.denied();
        }
        return archive ? CodeGenerator.archive(state.generator(), id) : CodeGenerator.preview(state.generator(), id);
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
        View current = policy.view(actor);
        SystemChanges.authorize(current, section);
        if (current.revision() != expected) {
            throw new SystemFailure(412, "REVISION_CONFLICT", "数据已更新，请刷新后重新核对");
        }

        var candidate = SystemChanges.apply(state, actor, method, section, id, input);
        SystemState next = parse(candidate.tree(), SystemState.class);
        SystemPolicy checked = new SystemPolicy(next, owner);
        policy.checkTargets(next);
        View view = checked.view(actor);
        persist(next, checked);
        // 一次性密钥仅随写入成功的这次响应交付，快照和普通读取都不持有明文。
        return new Change(view, candidate.issued());
    }

    /** 任务只在同一事务内读取当前状态并计算统计，整批进度与日志原子落盘。 */
    synchronized void tick(Instant now) {
        if (state.tasks().jobs().isEmpty()) {
            return;
        }
        var progress = TaskCenter.tick(state, now);
        if (progress == state.tasks()) {
            return;
        }
        checkStorage();
        SystemState next = state.withTaskProgress(progress);
        persist(next, new SystemPolicy(next, owner));
    }

    private void persist(SystemState next, SystemPolicy checked) {
        byte[] bytes;
        try {
            bytes = JSON.writeValueAsBytes(next);
            // 首次启用调度前为滚动日志预留容量，避免后续定时写入将快照撑满。
            // 已写入的日志计入预留区，达到条数上限后替换旧批次不再挤占配置空间。
            if (!next.tasks().jobs().isEmpty() && bytes.length > LocalSystemStore.LIMIT - 800 * 1024
                    && bytes.length - JSON.writeValueAsBytes(next.tasks().logs()).length
                    > LocalSystemStore.LIMIT - 800 * 1024) {
                throw SystemFailure.invalid("任务日志需预留 800 KiB，请释放文件或配置空间");
            }
        } catch (IOException failed) {
            throw new IllegalStateException("管理数据序列化失败");
        }
        if (bytes.length > LocalSystemStore.LIMIT) {
            throw SystemFailure.invalid("本机管理数据超过 4 MiB 容量上限");
        }
        store.write(bytes);
        // 落盘成功后再收回会话。若先收回再遇到写入失败，现有账号会被错误挤下线。
        monitor.configure(next.security());
        for (User user : state.users()) {
            if (!checked.accessible(user.id())) {
                monitor.revoke(user.id());
            }
        }
        state = next;
        policy = checked;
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
