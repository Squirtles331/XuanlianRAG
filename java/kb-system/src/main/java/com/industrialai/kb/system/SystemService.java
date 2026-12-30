package com.industrialai.kb.system;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.time.Clock;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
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
        var dictionary = view.dictionaries().stream().filter(row -> row.enabled() && row.id().equals(id))
                .findFirst().orElseThrow(SystemFailure::missing);
        return new Options(view.revision(), dictionary.items().stream().filter(Item::enabled)
                .sorted(Comparator.comparingInt(Item::sort).thenComparing(Item::value))
                .map(item -> new Option(item.label(), item.value())).toList());
    }

    record Options(int revision, List<Option> items) {
    }

    record Option(String label, String value) {
    }

    synchronized View change(UUID subject, int expected, String method, String section, String id, JsonNode input) {
        checkStorage();
        String actor = subject.toString();
        View current = policy.view(actor);
        SystemChanges.authorize(current, section);
        if (current.revision() != expected) {
            throw new SystemFailure(412, "REVISION_CONFLICT", "数据已更新，请刷新后重新核对");
        }

        ObjectNode candidate = SystemChanges.apply(state, actor, method, section, id, input);
        SystemState next = parse(candidate, SystemState.class);
        SystemPolicy checked = new SystemPolicy(next, owner);
        policy.checkTargets(next);
        View view = checked.view(actor);
        byte[] bytes;
        try {
            bytes = JSON.writeValueAsBytes(next);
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
        return view;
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
