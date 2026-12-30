package com.industrialai.kb.system;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemPolicy.View;
import com.industrialai.kb.system.SystemState.Item;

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
                state = decode(ProtocolJson.read(new ByteArrayInputStream(persisted), persisted.length));
                policy = new SystemPolicy(state, owner);
            }
        } catch (IOException | RuntimeException invalid) {
            throw new IllegalStateException("本机管理数据无法初始化，请核对文件、权限和管理主体");
        }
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
        if (!SystemState.SECTIONS.contains(section)) {
            throw SystemFailure.missing();
        }
        if (!current.writable().contains(section)) {
            throw SystemFailure.denied();
        }
        if (current.revision() != expected) {
            throw new SystemFailure(412, "REVISION_CONFLICT", "数据已更新，请刷新后重新核对");
        }

        // 复制当前快照，只修改被授权的集合。所有关系校验和响应投影均成功后才允许持久化。
        ObjectNode candidate = JSON.valueToTree(state);
        if (section.equals("settings")) {
            if (id != null || !(method.equals("PUT") || method.equals("DELETE"))) {
                throw SystemFailure.missing();
            }
            candidate.set("settings", method.equals("DELETE") ? JSON.valueToTree(SystemState.DEFAULTS) : input);
        } else {
            edit((ArrayNode) candidate.get(section), method, id, input);
        }
        candidate.put("revision", Math.incrementExact(expected));
        SystemState next = decode(candidate);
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
            throw SystemFailure.invalid("本机管理数据超过 2 MiB 容量上限");
        }
        store.write(bytes);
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

    private static void edit(ArrayNode rows, String method, String id, JsonNode input) {
        if (method.equals("POST") && id == null) {
            rows.add(input);
            return;
        }
        if (id == null || !(method.equals("PUT") || method.equals("DELETE"))) {
            throw SystemFailure.missing();
        }
        for (int index = 0; index < rows.size(); index++) {
            if (id.equals(rows.get(index).get("id").textValue())) {
                if (method.equals("DELETE")) {
                    rows.remove(index);
                } else if (id.equals(input.path("id").textValue())) {
                    rows.set(index, input);
                } else {
                    throw SystemFailure.invalid("不能修改已有标识");
                }
                return;
            }
        }
        throw SystemFailure.missing();
    }

    /** 用类型化结果回比原始树，拒绝 Jackson 的字符串转数值、浮点截断和默认值补齐。 */
    private static SystemState decode(JsonNode tree) {
        try {
            SystemState result = JSON.treeToValue(tree, SystemState.class);
            if (result != null && tree.equals(JSON.valueToTree(result))) {
                return result;
            }
        } catch (IOException | IllegalArgumentException malformed) {
            // 保持固定错误，不能返回 Jackson 的输入片段。
        }
        throw SystemFailure.invalid("请核对必填字段、数据类型及多余字段");
    }
}
