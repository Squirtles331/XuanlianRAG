package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;

/** 只保存类型化方案。预览与压缩包共用固定模板，不接触数据库、文件系统和脚本引擎。 */
final class CodeGenerator {
    private static final Pattern SQL_NAME = Pattern.compile("[a-z][a-z0-9]*(_[a-z0-9]+)*");
    private static final Pattern DEVICE = Pattern.compile("con|prn|aux|nul|com[0-9]|lpt[0-9]");
    private static final Set<String> KEYWORDS = Set.of((
            "abstract assert boolean break byte case catch char class const continue default do double else enum "
            + "extends final finally float for goto if implements import instanceof int interface long native new "
            + "package private protected public return short static strictfp super switch synchronized this throw "
            + "throws transient try void volatile while true false null var yield record sealed permits module "
            + "clone finalize getClass hashCode notify notifyAll toString wait equals constructor prototype then "
            + "select from where order group limit offset primary table column values insert update delete join "
            + "having drop create user alter and or not by distinct references index as all constraint unique "
            + "check on in into key returning union using asc desc grant revoke current_date current_timestamp "
            + "oid xmin xmax cmin cmax ctid tableoid").split(" "));
    // 实体名不得遮蔽固定模板中的类型或嵌套记录。
    private static final Set<String> TYPES = Set.of((
            "String Long Boolean Integer BigDecimal LocalDateTime Object Record Input Permission List ArrayList "
            + "DataSource Connection PreparedStatement ResultSet SQLException Repository IllegalArgumentException "
            + "JsonFormat JsonProperty HttpStatus ResponseStatusException RestController RequestMapping "
            + "RequestBody PathVariable GetMapping RequestParam PostMapping PutMapping DeleteMapping ResponseStatus").split(" "));
    private static final Column ID = new Column("id", "id", Kind.BIGINT, false);

    private CodeGenerator() {
    }

    enum Kind {
        BIGINT("bigint", "Long", "string"), INTEGER("integer", "Integer", "number"),
        VARCHAR("varchar(255)", "String", "string"), TEXT("text", "String", "string"),
        BOOLEAN("boolean", "Boolean", "boolean"), DECIMAL("numeric(18,4)", "BigDecimal", "string"),
        TIMESTAMP("timestamp", "LocalDateTime", "string");

        final String sql;
        final String java;
        final String client;

        Kind(String sql, String java, String client) {
            this.sql = sql;
            this.java = java;
            this.client = client;
        }
    }

    record Column(String name, String property, Kind type, boolean nullable) {
    }

    record Plan(String id, String name, String table, String packageName, String className,
            boolean client, List<Column> columns) {
        Plan {
            columns = List.copyOf(columns);
        }
    }

    private record Edit(String name, String table, String packageName, String className,
            boolean client, List<Column> columns) {
    }

    record State(List<Plan> plans) {
        State {
            plans = List.copyOf(plans);
        }

        static State empty() {
            return new State(List.of());
        }
    }

    record Source(String path, String content) {
    }

    record Preview(List<Source> files) {
    }

    record Archive(String name, String content) {
        @Override
        public String toString() {
            return "Archive[redacted]";
        }
    }

    private static boolean reserved(String part) {
        return KEYWORDS.contains(part) || DEVICE.matcher(part.toLowerCase(Locale.ROOT)).matches();
    }

    private static void sqlName(String name) {
        if (name.length() > 48 || !SQL_NAME.matcher(name).matches() || reserved(name) || name.startsWith("pg_")) {
            throw invalid("表名和列名须使用小写字母开头的下划线命名，最多 48 位，请避开保留字");
        }
    }

    /** 在加载快照及保存方案时都检查标识符，不接受自定义路径、SQL 类型片段或模板正文。 */
    static void validate(State state) {
        if (state.plans.size() > 32) {
            throw invalid("最多保存 32 个生成方案");
        }
        var ids = new HashSet<String>();
        var names = new HashSet<String>();
        var tables = new HashSet<String>();
        var classes = new HashSet<String>();
        for (Plan plan : state.plans) {
            try {
                if (!ProtocolJson.uuid(plan.id).toString().equals(plan.id) || !ids.add(plan.id)) {
                    throw invalid("方案标识无效");
                }
            } catch (IllegalArgumentException malformed) {
                throw invalid("方案标识无效");
            }
            if (!plan.name.matches("[\\p{IsHan}A-Za-z0-9][\\p{IsHan}A-Za-z0-9 _-]{0,47}")
                    || !plan.name.equals(plan.name.strip())) {
                throw invalid("方案名称须为 1 至 48 个汉字、字母、数字、空格或连接符");
            }
            sqlName(plan.table);
            if (plan.packageName.length() > 90 || !plan.packageName.matches("[a-z][a-z0-9]{0,23}(\\.[a-z][a-z0-9]{0,23}){1,5}")
                    || plan.packageName.matches("(java|javax|jdk|sun|jakarta)\\..*")) {
                throw invalid("Java 包名须为 2 至 6 段小写字母或数字，且不能占用系统包");
            }
            for (String segment : plan.packageName.split("\\.")) {
                if (reserved(segment)) {
                    throw invalid("Java 包名包含保留字");
                }
            }
            if (!plan.className.matches("[A-Z][A-Za-z0-9]{0,39}") || reserved(plan.className)
                    || TYPES.contains(plan.className)) {
                throw invalid("实体类名须为大写字母开头的 1 至 40 位字母或数字，请避开模板类型名");
            }
            if (!names.add(plan.name.toLowerCase(Locale.ROOT)) || !tables.add(plan.table)) {
                throw conflict("已有同名方案或表，请编辑原方案");
            }
            for (String suffix : List.of("", "Repository", "Controller")) {
                if (!classes.add((plan.className + suffix).toLowerCase(Locale.ROOT))) {
                    throw conflict("生成的类名与现有方案冲突");
                }
            }
            if (plan.columns.size() < 2 || plan.columns.size() > 32 || !ID.equals(plan.columns.get(0))) {
                throw invalid("首列须为不可空的 id BIGINT 主键，另需 1 至 31 个业务字段");
            }
            var columns = new HashSet<String>();
            var properties = new HashSet<String>();
            for (Column column : plan.columns) {
                sqlName(column.name);
                if (!column.property.matches("[a-z][A-Za-z0-9]{0,47}") || reserved(column.property)) {
                    throw invalid("Java 属性须为小写字母开头的 1 至 48 位字母或数字，请避开保留字");
                }
                if (!columns.add(column.name) || !properties.add(column.property.toLowerCase(Locale.ROOT))) {
                    throw invalid("列名和属性名不能重复");
                }
            }
        }
    }

    static State change(State state, String method, String id, JsonNode input) {
        var plans = new ArrayList<>(state.plans);
        boolean create = method.equals("POST") && id == null;
        int index = create ? plans.size() : plans.indexOf(find(state, id));
        if (create || method.equals("PUT")) {
            var edit = SystemService.parse(input, Edit.class);
            var plan = new Plan(create ? UUID.randomUUID().toString() : id, edit.name, edit.table,
                    edit.packageName, edit.className, edit.client, edit.columns);
            if (create) {
                plans.add(plan);
            } else {
                plans.set(index, plan);
            }
        } else if (method.equals("DELETE") && input == null) {
            plans.remove(index);
        } else {
            throw missing();
        }
        var next = new State(plans);
        validate(next);
        return next;
    }

    private static Plan find(State state, String id) {
        return state.plans.stream().filter(plan -> plan.id.equals(id)).findFirst().orElseThrow(SystemFailure::missing);
    }

    static Preview preview(State state, String id) {
        Plan plan = find(state, id);
        validate(new State(List.of(plan)));
        return new Preview(CodeGenSources.render(plan));
    }

    static Archive archive(State state, String id) {
        var bytes = new ByteArrayOutputStream();
        try (var zip = new ZipOutputStream(bytes, StandardCharsets.UTF_8)) {
            for (Source file : preview(state, id).files) {
                var entry = new ZipEntry(file.path);
                entry.setTimeLocal(LocalDateTime.of(2000, 1, 1, 0, 0));
                zip.putNextEntry(entry);
                zip.write(file.content.getBytes(StandardCharsets.UTF_8));
                zip.closeEntry();
            }
        } catch (IOException failed) {
            throw new SystemFailure(503, "UNAVAILABLE", "生成压缩包失败");
        }
        return new Archive(find(state, id).table + ".zip", Base64.getEncoder().encodeToString(bytes.toByteArray()));
    }
}
