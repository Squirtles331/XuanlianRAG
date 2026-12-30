package com.industrialai.kb.system;

import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.industrialai.kb.system.SystemState.Department;
import com.industrialai.kb.system.SystemState.User;

/** 角色的数据范围只作用于该角色授予的页面。不能借无关角色放大查询范围。 */
final class RoleAccess {
    static final List<String> ACTIONS = List.of("dictionaries.create", "dictionaries.edit", "dictionaries.delete",
            "settings.edit", "settings.reset", "branding.edit", "branding.reset");
    static final Rule LEGACY = new Rule("ALL", List.of(), ACTIONS);
    private static final Set<String> SCOPES = Set.of("ALL", "SELF", "DEPARTMENT", "TREE", "CUSTOM");

    private RoleAccess() {
    }

    record Rule(String scope, List<String> departments, List<String> actions) {
        Rule {
            departments = List.copyOf(departments);
            actions = List.copyOf(actions);
        }
    }

    static void validate(SystemState state, Set<String> roles, Set<String> departments) {
        if (!roles.containsAll(state.roleAccess().keySet())) {
            throw SystemFailure.conflict("数据权限关联的角色不存在");
        }
        for (var rule : state.roleAccess().values()) {
            if (!SCOPES.contains(rule.scope()) || rule.scope().equals("CUSTOM") == rule.departments().isEmpty()
                    || new HashSet<>(rule.departments()).size() != rule.departments().size()
                    || new HashSet<>(rule.actions()).size() != rule.actions().size() || !ACTIONS.containsAll(rule.actions())) {
                throw SystemFailure.invalid("请核对数据范围、自定义部门和操作权限");
            }
            if (!departments.containsAll(rule.departments())) {
                throw SystemFailure.conflict("角色授权的部门不存在，请先调整数据范围");
            }
        }
    }

    static String action(String section, String method) {
        if (section.equals("dictionaries")) {
            return switch (method) {
                case "POST" -> "dictionaries.create";
                case "PUT" -> "dictionaries.edit";
                default -> "dictionaries.delete";
            };
        }
        if (section.equals("settings") || section.equals("branding") || section.equals("brandImages")) {
            return (section.equals("settings") ? "settings" : "branding") + (method.equals("DELETE") ? ".reset" : ".edit");
        }
        return "";
    }

    /** 每个页面单独累加已启用角色的授权，树形视图中不能带出未获授权的上级名称和编号。 */
    static final class Selection {
        private final Map<String, Department> departments;
        private final User self;
        private final Set<String> visible = new HashSet<>();
        private boolean all;
        private boolean own;

        Selection(User self, Map<String, Department> departments) {
            this.self = self;
            this.departments = departments;
        }

        void include(Rule rule) {
            String current = self.departmentId();
            switch (rule.scope()) {
                case "ALL" -> all = true;
                case "SELF" -> own = true;
                case "CUSTOM" -> visible.addAll(rule.departments());
                case "TREE", "DEPARTMENT" -> {
                    own = true;
                    if (current.isEmpty()) {
                        return;
                    }
                    visible.add(current);
                    if (rule.scope().equals("TREE")) {
                        for (Department d : departments.values()) {
                            for (String id = d.parentId(); !id.isEmpty(); id = departments.get(id).parentId()) {
                                if (id.equals(current)) {
                                    visible.add(d.id());
                                    break;
                                }
                            }
                        }
                    }
                }
                default -> throw SystemFailure.denied();
            }
        }

        boolean user(User user) {
            return all || own && user.id().equals(self.id()) || visible.contains(user.departmentId());
        }

        boolean department(String id) {
            return all || visible.contains(id) || own && !id.isEmpty() && id.equals(self.departmentId());
        }

        Department project(Department row) {
            return row.parentId().isEmpty() || department(row.parentId()) ? row
                    : new Department(row.id(), row.name(), "", row.sort(), row.enabled());
        }
    }
}
