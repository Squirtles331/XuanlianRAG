package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.zip.ZipInputStream;

import javax.tools.DiagnosticCollector;
import javax.tools.JavaFileObject;
import javax.tools.SimpleJavaFileObject;
import javax.tools.ToolProvider;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.CodeGenerator.Source;
import com.industrialai.kb.system.CodeGenerator.State;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/** 使用 JDK 编译器验证实际归档中的源码，禁止注解处理，不连接数据库。 */
class CodeGeneratorTest {
    private static final ObjectMapper JSON = new ObjectMapper();

    private static ObjectNode fixture() {
        var plan = JSON.createObjectNode().put("name", "设备台账").put("table", "asset_device")
                .put("packageName", "com.example.asset").put("className", "Device").put("client", true);
        var columns = plan.putArray("columns");
        columns.addObject().put("name", "id").put("property", "id").put("type", "BIGINT").put("nullable", false);
        columns.addObject().put("name", "device_name").put("property", "label").put("type", "VARCHAR")
                .put("nullable", false);
        return plan;
    }

    private static State create(ObjectNode input) {
        return CodeGenerator.change(State.empty(), "POST", null, input);
    }

    @Test
    void compilesArchivedSpringCrudForEveryTypeAndChecksPreviewParity(@TempDir Path output) throws IOException {
        var input = fixture();
        for (CodeGenerator.Kind kind : CodeGenerator.Kind.values()) {
            int i = input.get("columns").size();
            input.withArray("columns").addObject().put("name", "value_" + i).put("property", "field" + i)
                    .put("type", kind.name()).put("nullable", true);
        }
        State state = create(input);
        String id = state.plans().get(0).id();
        var archive = CodeGenerator.archive(state, id);
        assertThat(archive.name()).isEqualTo("asset_device.zip");
        assertThat(CodeGenerator.archive(state, id)).isEqualTo(archive);
        var files = new LinkedHashMap<String, String>();
        var sources = new ArrayList<JavaFileObject>();
        try (var stream = new ZipInputStream(new ByteArrayInputStream(Base64.getDecoder().decode(archive.content())))) {
            for (var entry = stream.getNextEntry(); entry != null; entry = stream.getNextEntry()) {
                String name = entry.getName();
                assertThat(name).doesNotContain("..", "\\", ":").doesNotStartWith("/");
                String source = new String(stream.readAllBytes(), StandardCharsets.UTF_8);
                assertThat(files.put(name, source)).isNull();
                if (name.endsWith(".java")) {
                    sources.add(new SimpleJavaFileObject(URI.create("string:///" + name), JavaFileObject.Kind.SOURCE) {
                        @Override
                        public CharSequence getCharContent(boolean ignoreEncodingErrors) {
                            return source;
                        }
                    });
                }
            }
        }
        assertThat(files).hasSize(7);
        assertThat(sources).hasSize(3);
        for (Source source : CodeGenerator.preview(state, id).files()) {
            assertThat(files).containsEntry(source.path(), source.content());
        }
        assertThat(files.get("sql/asset_device.sql")).contains("\"device_name\" varchar(255) NOT NULL", "PRIMARY KEY");
        assertThat(files.get("client/asset_device.ts")).contains("id: string", "label: string", "/api/generated/asset-device");
        assertThat(files.get("client/DevicePage.vue")).contains("from './asset_device'", "props.request",
                "api.list(", "api.get(", "api.update(", "api.create(", "api.remove(", "window.confirm",
                "field2: nulls.field2 ? null : value('field2')", "BigInt.asIntN", "Number(value('field3'))")
                .doesNotContain("v-html", "@TABLE@", "@BINDINGS@", "@FIELDS@");
        String root = "src/main/java/com/example/asset/Device";
        assertThat(files.get(root + ".java")).contains("JsonFormat.Shape.STRING", ".scale() > 4",
                ".getNano() % 1000 != 0");
        assertThat(files.get(root + "Repository.java")).contains("statement.setObject(1, input.label())",
                "WHERE id = ?", "VALUES (?,", "statement.setLong(9, id)");
        assertThat(files.get(root + "Controller.java")).contains("permission.allows", "@PutMapping", "@DeleteMapping");
        var compiler = ToolProvider.getSystemJavaCompiler();
        var diagnostics = new DiagnosticCollector<JavaFileObject>();
        var options = List.of("--release", "17", "-proc:none", "-classpath", System.getProperty("java.class.path"),
                "-d", output.toString());
        try (var manager = compiler.getStandardFileManager(diagnostics, null, StandardCharsets.UTF_8)) {
            boolean compiled = compiler.getTask(null, manager, diagnostics, options, null, sources).call();
            assertThat(compiled).as("生成的源码应能编译 %s", diagnostics.getDiagnostics()).isTrue();
        }
        assertThat(output.resolve("com/example/asset/DeviceController.class")).exists();
    }

    @Test
    void roundTripsUpdatesAndRemovesOnlySelectedScheme() {
        var state = create(fixture());
        var restored = SystemService.parse(JSON.valueToTree(state), State.class);
        CodeGenerator.validate(restored);
        assertThat(restored).isEqualTo(state);
        String id = state.plans().get(0).id();
        var input = fixture().put("client", false);
        input.withArray("columns").addObject().put("name", "active").put("property", "enabled")
                .put("type", "BOOLEAN").put("nullable", true);
        State updated = CodeGenerator.change(restored, "PUT", id, input);
        assertThat(CodeGenerator.preview(updated, id).files()).hasSize(5).extracting(Source::path)
                .doesNotContain("client/asset_device.ts", "client/DevicePage.vue");
        assertThat(CodeGenerator.preview(updated, id).files().get(0).content()).contains("Boolean enabled");
        assertThat(state.plans().get(0).columns()).hasSize(2);
        assertThat(CodeGenerator.change(updated, "DELETE", id, null)).isEqualTo(State.empty());
        assertThatThrownBy(() -> CodeGenerator.preview(State.empty(), id)).isInstanceOf(SystemFailure.class);
        assertThatThrownBy(() -> CodeGenerator.change(updated, "POST", null, fixture()))
                .isInstanceOfSatisfying(SystemFailure.class, error -> assertThat(error.status).isEqualTo(409));
    }

    @ParameterizedTest
    @ValueSource(strings = {"..", "com/evil", "com.class", "java.spoof", "com.con", "select",
            "asset;drop", "a\\b", "x\" + 1", "a\nb", "a%1$s", "a中", "CON", "Lpt1"})
    void rejectsUnsafeNamesWithoutEchoingInput(String value) {
        for (String key : List.of("packageName", "table", "className")) {
            invalid(fixture().put(key, value));
        }
    }

    @Test
    void rejectsAmbiguousBindingsAndOversizedPlans() {
        for (String property : List.of("id", "getClass", "record", "toString", "class", "wait", "a();")) {
            var input = fixture();
            ((ObjectNode) input.path("columns").get(1)).put("property", property);
            invalid(input);
        }
        for (String field : List.of("name", "type", "nullable")) {
            var input = fixture();
            ((ObjectNode) input.path("columns").get(1)).put(field, field.equals("name") ? "id" : "false");
            invalid(input);
        }
        invalid(fixture().put("className", "String"));
        invalid(fixture().put("template", "arbitrary"));
        var input = fixture();
        input.withArray("columns").remove(0);
        invalid(input);
        var large = fixture();
        for (int i = 0; i < 31; i++) {
            large.withArray("columns").addObject().put("name", "f" + i).put("property", "f" + i)
                    .put("type", "TEXT").put("nullable", false);
        }
        invalid(large);
    }

    private static void invalid(ObjectNode input) {
        assertThatThrownBy(() -> create(input)).isInstanceOfSatisfying(SystemFailure.class, failure -> {
            assertThat(failure.status).isEqualTo(422);
            assertThat(failure.getCause()).isNull();
        });
    }
}
