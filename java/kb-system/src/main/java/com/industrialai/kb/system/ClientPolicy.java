package com.industrialai.kb.system;

import java.util.ArrayList;
import java.util.List;

import com.fasterxml.jackson.databind.JsonNode;

/**
 * 客户端只选择更严格的会话边界，不授权业务能力。始终保留 Web 登录入口，
 * 防止管理员在禁用其它客户端后无法再调整策略。
 */
record ClientPolicy(String id, boolean enabled, int idleMinutes, int sessionMinutes) {

    static final List<ClientPolicy> DEFAULTS = List.of(new ClientPolicy("web", true, 480, 480),
            new ClientPolicy("mobile", true, 30, 480), new ClientPolicy("terminal", true, 10, 120));

    static ClientPolicy find(List<ClientPolicy> policies, String id) {
        return policies.stream().filter(item -> item.id().equals(id)).findFirst().orElseThrow(SystemFailure::missing);
    }

    static void validate(List<ClientPolicy> policies) {
        if (!policies.stream().map(ClientPolicy::id).toList().equals(DEFAULTS.stream().map(ClientPolicy::id).toList())
                || !find(policies, "web").enabled()) {
            throw SystemFailure.invalid("请保留三种内置客户端，Web 浏览器必须启用");
        }
        for (var client : policies) {
            if (client.idleMinutes() < 1 || client.sessionMinutes() > 480 || client.idleMinutes() > client.sessionMinutes()) {
                throw SystemFailure.invalid("客户端时限为 1 至 480 分钟，空闲时限不能超过会话总时长");
            }
        }
    }

    static List<ClientPolicy> change(List<ClientPolicy> policies, String method, String id, JsonNode input) {
        var old = find(policies, id);
        var updated = switch (method) {
            case "PUT" -> SystemService.parse(input, ClientPolicy.class);
            case "DELETE" -> find(DEFAULTS, id);
            default -> throw SystemFailure.missing();
        };
        if (!old.id().equals(updated.id())) {
            throw SystemFailure.invalid("客户端标识不可修改");
        }
        List<ClientPolicy> result = new ArrayList<>(policies);
        result.set(result.indexOf(old), updated);
        validate(result);
        return List.copyOf(result);
    }
}
