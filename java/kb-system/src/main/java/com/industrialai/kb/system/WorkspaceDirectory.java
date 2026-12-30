package com.industrialai.kb.system;

import java.time.Clock;
import java.time.Instant;
import java.util.Collection;
import java.util.HashMap;
import java.util.Map;

import com.industrialai.kb.system.SystemPolicy.TenantScope;
import com.industrialai.kb.system.SystemPolicy.View;

/**
 * 根据当前快照构造主体与应用的唯一归属。请求路径、租户标识头和浏览器状态均不参与路由。
 * 禁用或过期的空间仍占用原标识，避免同名主体或应用自动落入其他空间。
 */
final class WorkspaceDirectory {
    private final Map<String, Space> spaces = new HashMap<>();
    private final Map<String, Space> subjects = new HashMap<>();
    private final Map<String, Space> applications = new HashMap<>();

    record Space(String id, SystemState state, SystemPolicy policy, TenantCenter.Tenant tenant,
            TenantCenter.Plan plan, SessionMonitor monitor) {
        boolean active(Instant now) {
            return tenant == null || tenant.active(plan, now);
        }

        boolean permits(String feature, Instant now) {
            return active(now) && (plan == null || plan.features().contains(feature));
        }

        View view(String subject, Instant now) {
            if (!active(now)) {
                throw SystemFailure.denied();
            }
            TenantScope scope = tenant == null ? null : new TenantScope(id, tenant.name(), plan.name(),
                    tenant.expiresAt(), plan.maxUsers(), state.users().size() + 1, plan.features());
            return policy.view(subject, scope, now);
        }
    }

    WorkspaceDirectory(SystemState root, String owner, Clock clock, WorkspaceDirectory previous) {
        TenantCenter.validate(root);
        add("", root, owner, null, null, clock, previous);
        var tenancy = root.tenancy();
        for (var tenant : tenancy.tenants()) {
            add(tenant.id(), tenancy.spaces().get(tenant.id()), tenant.adminId(), tenant,
                    tenancy.plan(tenant.planId()), clock, previous);
        }
    }

    private void add(String id, SystemState state, String owner, TenantCenter.Tenant tenant,
            TenantCenter.Plan plan, Clock clock, WorkspaceDirectory previous) {
        Space old = previous == null ? null : previous.spaces.get(id);
        var policy = new SystemPolicy(state, owner);
        var monitor = old == null ? new SessionMonitor(clock) : old.monitor();
        Space space = new Space(id, state, policy, tenant, plan, monitor);
        spaces.put(id, space);
        subjects.put(owner, space);
        state.users().forEach(user -> subjects.put(user.id(), space));
        for (var entry : state.applications().items()) {
            if (applications.putIfAbsent(entry.application().accessKey(), space) != null) {
                throw SystemFailure.conflict("应用访问标识必须唯一");
            }
        }
    }

    /** 只有整体校验和原子写入均成功后才能修改已有会话。续期也不能复活过期前的会话。 */
    void activate(WorkspaceDirectory previous, Instant now) {
        if (previous != null) {
            for (Space old : previous.all()) {
                Space current = spaces.get(old.id());
                if (current == null || !current.active(now) || !old.active(now)) {
                    old.monitor().endSessions();
                } else {
                    for (var user : old.state().users()) {
                        if (!current.policy().accessible(user.id())) {
                            old.monitor().revoke(user.id());
                        }
                    }
                }
            }
        }
        all().forEach(space -> space.monitor().configure(space.state().security(), space.state().clients()));
    }

    Collection<Space> all() {
        return spaces.values();
    }

    Space space(String tenantId) {
        return spaces.get(tenantId);
    }

    Space platform() {
        return spaces.get("");
    }

    Space find(String subject) {
        return subjects.get(subject);
    }

    Space require(String subject, Instant now) {
        Space space = find(subject);
        if (space == null || !space.active(now) || !space.policy().accessible(subject)) {
            throw SystemFailure.denied();
        }
        return space;
    }

    Space application(String key) {
        return applications.get(key);
    }
}
