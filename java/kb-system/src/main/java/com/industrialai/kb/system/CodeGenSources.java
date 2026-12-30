package com.industrialai.kb.system;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.stream.Collectors;

import com.industrialai.kb.system.CodeGenerator.Column;
import com.industrialai.kb.system.CodeGenerator.Kind;
import com.industrialai.kb.system.CodeGenerator.Plan;
import com.industrialai.kb.system.CodeGenerator.Source;

/** 固定的 PostgreSQL、Spring Web 和同源客户端模板，仅插入已由生成器严格校验的标识符。 */
final class CodeGenSources {
    private CodeGenSources() {
    }

    static List<Source> render(Plan plan) {
        var files = new ArrayList<Source>();
        String root = "src/main/java/" + plan.packageName().replace('.', '/') + "/" + plan.className();
        String endpoint = "/api/generated/" + plan.table().replace('_', '-');
        List<Column> fields = plan.columns().subList(1, plan.columns().size());
        files.add(new Source(root + ".java", entity(plan, fields)));
        files.add(new Source(root + "Repository.java", repository(plan, fields)));
        files.add(new Source(root + "Controller.java", controller(plan, endpoint)));
        files.add(new Source("sql/" + plan.table() + ".sql", ddl(plan, fields)));
        if (plan.client()) {
            files.add(new Source("client/" + plan.table() + ".ts", client(plan, endpoint)));
            files.add(new Source("client/" + plan.className() + "Page.vue", CodeGenPage.render(plan, fields)));
        }
        files.add(new Source("README.md", """
                # %1$s

                适用于 Java 17 和 Spring Boot 3。将源码置于组件扫描范围，使用 spring-boot-starter-web、
                spring-boot-starter-jdbc 和 PostgreSQL 驱动。先在独立开发库审核建表脚本，配置应用自己的 DataSource。
                此脚本只用于新表，不执行结构迁移。时间列采用不含时区的本地时间。

                宿主应用必须提供 %1$sController.Permission Bean，依据当前用户校验 read、create、update、delete 权限。
                未配置该 Bean 时控制器不能启动。模板按整张表授权，需要租户或行级隔离时应先完善查询范围。
                上线前还需接入业务校验、审计、异常脱敏及宿主的认证和防跨站请求机制。

                GET %2$s 支持 after 和 limit，按主键递增返回最多 100 条。
                POST 使用不含主键的完整 JSON 对象。GET、PUT、DELETE 在地址后追加 /{id}。
                PUT 为全量替换，可空属性应显式传 null。BIGINT 和 DECIMAL 在 JSON 中使用字符串以保留精度。
                DECIMAL 最多 14 位整数和 4 位小数，TIMESTAMP 最多使用微秒精度。
                %3$s
                """.formatted(plan.className(), endpoint, plan.client() ? """

                将 client 下两个文件放在 Vue 3 + TypeScript 项目的同一目录，目标 ES2020 或以上。
                导入 %1$sPage.vue 后使用 <%1$sPage :request="authenticatedFetch" />。
                宿主提供兼容 fetch 的函数，负责附带身份、跨站请求保护并返回原始 Response。
                """.formatted(plan.className()) : "")));
        return List.copyOf(files);
    }

    private static String component(Column field) {
        String format = field.type() == Kind.BIGINT || field.type() == Kind.DECIMAL
                ? "@JsonFormat(shape = JsonFormat.Shape.STRING) " : "";
        return "@JsonProperty(\"" + field.property() + "\") " + format + field.type().java + " " + field.property();
    }

    private static String entity(Plan plan, List<Column> fields) {
        var checks = new StringBuilder();
        for (Column field : fields) {
            String name = field.property();
            if (!field.nullable()) {
                checks.append("            if (").append(name).append(" == null) throw new IllegalArgumentException(\"")
                        .append(name).append(" is required\");\n");
            }
            // 写入前拒绝数据库会静默舍入的值。用 long 做位数差，避免极端指数导致 int 溢出。
            String invalid = switch (field.type()) {
                case VARCHAR -> name + ".codePointCount(0, " + name + ".length()) > 255 || " + name + ".indexOf(0) >= 0";
                case TEXT -> name + ".indexOf(0) >= 0";
                case DECIMAL -> name + ".scale() > 4 || (long) " + name + ".precision() - " + name + ".scale() > 14";
                case TIMESTAMP -> name + ".getNano() % 1000 != 0";
                default -> "";
            };
            if (!invalid.isEmpty()) {
                checks.append("            if (").append(name).append(" != null && (").append(invalid)
                        .append(")) throw new IllegalArgumentException(\"Invalid ").append(name).append("\");\n");
            }
        }
        return """
                package %s;

                import java.math.BigDecimal;
                import java.time.LocalDateTime;
                import com.fasterxml.jackson.annotation.JsonFormat;
                import com.fasterxml.jackson.annotation.JsonProperty;

                public record %s(
                        %s) {
                    public record Input(
                            %s) {
                        public Input {
                %s        }
                    }
                }
                """.formatted(plan.packageName(), plan.className(),
                plan.columns().stream().map(CodeGenSources::component).collect(Collectors.joining(",\n        ")),
                fields.stream().map(CodeGenSources::component).collect(Collectors.joining(",\n            ")), checks);
    }

    private static String ddl(Plan plan, List<Column> fields) {
        return "CREATE TABLE \"" + plan.table() + "\" (\n    \"id\" bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,\n"
                + fields.stream().map(field -> "    \"" + field.name() + "\" " + field.type().sql
                        + (field.nullable() ? "" : " NOT NULL")).collect(Collectors.joining(",\n")) + "\n);\n";
    }

    // SQL 标识符保持 PostgreSQL 双引号，预编译参数只用于运行时值。
    private static String identifier(String name) {
        return "\\\"" + name + "\\\"";
    }

    private static String repository(Plan plan, List<Column> fields) {
        String table = identifier(plan.table());
        String columns = fields.stream().map(field -> identifier(field.name())).collect(Collectors.joining(", "));
        String setters = fields.stream().map(field -> identifier(field.name()) + " = ?").collect(Collectors.joining(", "));
        String params = String.join(", ", Collections.nCopies(fields.size(), "?"));
        var bindings = new StringBuilder();
        for (int index = 0; index < fields.size(); index++) {
            bindings.append("        statement.setObject(").append(index + 1).append(", input.")
                    .append(fields.get(index).property()).append("());\n");
        }
        String reads = plan.columns().stream().map(field -> "rows.getObject(\"" + field.name() + "\", "
                + field.type().java + ".class)").collect(Collectors.joining(",\n                "));
        return """
                package %1$s;

                import java.math.BigDecimal;
                import java.time.LocalDateTime;
                import java.sql.PreparedStatement;
                import java.sql.ResultSet;
                import java.sql.SQLException;
                import java.util.ArrayList;
                import java.util.List;
                import javax.sql.DataSource;
                import org.springframework.stereotype.Repository;

                @Repository
                public class %2$sRepository {
                    private static final String SELECT = "SELECT id, %3$s FROM %4$s";
                    private static final String INSERT = "INSERT INTO %4$s (%3$s) VALUES (%5$s) RETURNING id, %3$s";
                    private static final String UPDATE = "UPDATE %4$s SET %6$s WHERE id = ? RETURNING id, %3$s";
                    private static final String DELETE = "DELETE FROM %4$s WHERE id = ?";
                    private final DataSource source;

                    public %2$sRepository(DataSource source) {
                        this.source = source;
                    }

                    private static %2$s read(ResultSet rows) throws SQLException {
                        return new %2$s(
                                %7$s);
                    }

                    private static void bind(PreparedStatement statement, %2$s.Input input) throws SQLException {
                %8$s    }

                    public List<%2$s> list(long after, int limit) throws SQLException {
                        try (var connection = source.getConnection();
                                var statement = connection.prepareStatement(SELECT + " WHERE id > ? ORDER BY id LIMIT ?")) {
                            statement.setLong(1, after);
                            statement.setInt(2, limit);
                            var result = new ArrayList<%2$s>();
                            try (var rows = statement.executeQuery()) {
                                while (rows.next()) result.add(read(rows));
                            }
                            return result;
                        }
                    }

                    public %2$s find(long id) throws SQLException {
                        try (var connection = source.getConnection();
                                var statement = connection.prepareStatement(SELECT + " WHERE id = ?")) {
                            statement.setLong(1, id);
                            return one(statement);
                        }
                    }

                    public %2$s save(Long id, %2$s.Input input) throws SQLException {
                        try (var connection = source.getConnection();
                                var statement = connection.prepareStatement(id == null ? INSERT : UPDATE)) {
                            bind(statement, input);
                            if (id != null) statement.setLong(%9$s, id);
                            return one(statement);
                        }
                    }

                    private static %2$s one(PreparedStatement statement) throws SQLException {
                        try (var rows = statement.executeQuery()) {
                            return rows.next() ? read(rows) : null;
                        }
                    }

                    public boolean delete(long id) throws SQLException {
                        try (var connection = source.getConnection(); var statement = connection.prepareStatement(DELETE)) {
                            statement.setLong(1, id);
                            return statement.executeUpdate() == 1;
                        }
                    }
                }
                """.formatted(plan.packageName(), plan.className(), columns, table, params, setters, reads, bindings,
                fields.size() + 1);
    }

    private static String controller(Plan plan, String endpoint) {
        return """
                package %1$s;

                import java.sql.SQLException;
                import java.util.List;
                import org.springframework.http.HttpStatus;
                import org.springframework.web.bind.annotation.*;
                import org.springframework.web.server.ResponseStatusException;

                @RestController
                @RequestMapping("%3$s")
                public class %2$sController {
                    public interface Permission {
                        boolean allows(String action);
                    }

                    private final %2$sRepository repository;
                    private final Permission permission;

                    public %2$sController(%2$sRepository repository, Permission permission) {
                        this.repository = repository;
                        this.permission = permission;
                    }

                    private void require(String action) {
                        if (!permission.allows(action)) throw new ResponseStatusException(HttpStatus.FORBIDDEN);
                    }

                    private static %2$s found(%2$s value) {
                        if (value == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND);
                        return value;
                    }

                    @GetMapping
                    public List<%2$s> list(@RequestParam(name = "after", defaultValue = "0") long after,
                            @RequestParam(name = "limit", defaultValue = "20") int limit) throws SQLException {
                        require("read");
                        if (after < 0 || limit < 1 || limit > 100) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
                        return repository.list(after, limit);
                    }

                    @GetMapping("/{id}")
                    public %2$s get(@PathVariable("id") long id) throws SQLException {
                        require("read");
                        return found(repository.find(id));
                    }

                    @PostMapping
                    @ResponseStatus(HttpStatus.CREATED)
                    public %2$s create(@RequestBody %2$s.Input input) throws SQLException {
                        require("create");
                        return repository.save(null, input);
                    }

                    @PutMapping("/{id}")
                    public %2$s update(@PathVariable("id") long id, @RequestBody %2$s.Input input) throws SQLException {
                        require("update");
                        return found(repository.save(id, input));
                    }

                    @DeleteMapping("/{id}")
                    @ResponseStatus(HttpStatus.NO_CONTENT)
                    public void delete(@PathVariable("id") long id) throws SQLException {
                        require("delete");
                        if (!repository.delete(id)) throw new ResponseStatusException(HttpStatus.NOT_FOUND);
                    }
                }
                """.formatted(plan.packageName(), plan.className(), endpoint);
    }

    private static String client(Plan plan, String endpoint) {
        String attributes = plan.columns().stream().map(field -> "  " + field.property() + ": " + field.type().client
                + (field.nullable() ? " | null" : "")).collect(Collectors.joining("\n"));
        return """
                export interface Row {
                %s
                }
                export type Input = Omit<Row, 'id'>

                // 向 request 注入宿主应用的身份与跨站请求保护。
                export function client(request: typeof fetch = fetch) {
                  const base = '%s'
                  const path = (id: string) => {
                    if (!/^[1-9][0-9]*$/.test(id)) throw new Error('Invalid id')
                    return '/' + id
                  }
                  async function send<T>(method: string, suffix: string, input?: Input): Promise<T> {
                    const response = await request(base + suffix, {
                      method, mode: 'same-origin', redirect: 'error',
                      headers: input ? { 'Content-Type': 'application/json' } : {},
                      body: input ? JSON.stringify(input) : null,
                    })
                    if (!response.ok) throw new Error('HTTP ' + response.status)
                    return response.status === 204 ? undefined as T : response.json()
                  }
                  return {
                    list: (after = '0', limit = 20) => send<Row[]>('GET', '?' + new URLSearchParams({ after, limit: String(limit) })),
                    get: (id: string) => send<Row>('GET', path(id)),
                    create: (input: Input) => send<Row>('POST', '', input),
                    update: (id: string, input: Input) => send<Row>('PUT', path(id), input),
                    remove: (id: string) => send<void>('DELETE', path(id)),
                  }
                }
                """.formatted(attributes, endpoint);
    }
}
