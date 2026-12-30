package com.industrialai.kb.config;

import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.util.UUID;

import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;

/**
 * 读取本机启动和开发配置，避免将无效输入包含在启动异常中。
 *
 * <p>这里只保存端口和文件位置。实际卷、权限与凭据内容由登记组件核验，
 * 并在每次认证时重新读取。
 */
final class KbLocalSettings {

    private static final String BROWSER_PORT = "KB_BROWSER_PORT";
    private static final String PYTHON_PORT = "KB_PYTHON_PORT";
    private static final String RUNTIME_DIRECTORY = "KB_JAVA_RUNTIME_DIR";
    private static final String REGISTRY_FILE = "KB_JAVA_REGISTRY_FILE";
    static final String SYSTEM_ADMIN = "KB_SYSTEM_ADMIN";

    final int browserPort;
    final int pythonPort;
    final Path runtimeDirectory;
    final Path registryFile;
    final boolean systemEnabled;

    private KbLocalSettings(int browserPort, int pythonPort, Path runtimeDirectory, Path registryFile, boolean systemEnabled) {
        this.browserPort = browserPort;
        this.pythonPort = pythonPort;
        this.runtimeDirectory = runtimeDirectory;
        this.registryFile = registryFile;
        this.systemEnabled = systemEnabled;
    }

    static void validateStartup(Environment environment) {
        String enabled = value(environment, KbDevelopment.DEV_ENABLED);
        if (enabled != null && !enabled.equalsIgnoreCase("true") && !enabled.equalsIgnoreCase("false")) {
            throw new IllegalStateException("知识库开发开关配置无效");
        }
        if ("true".equalsIgnoreCase(enabled) && !environment.acceptsProfiles(Profiles.of(KbDevelopment.DEV_PROFILE))) {
            throw new IllegalStateException("知识库业务要求显式 dev profile，且不可与生产 profile 并用");
        }
        if (environment.containsProperty(SYSTEM_ADMIN)) {
            if (!"true".equalsIgnoreCase(enabled)) {
                throw new IllegalStateException("系统管理要求显式开启本机开发模式");
            }
            systemAdmin(environment);
        }
        if (environment.containsProperty("management.server.port")) {
            throw new IllegalStateException("健康探针须与 Java 服务共用环回监听");
        }
        port(environment, "server.port", 8080, 0);
    }

    static UUID systemAdmin(Environment environment) {
        String raw = value(environment, SYSTEM_ADMIN);
        try {
            UUID id = ProtocolJson.uuid(raw);
            if (id.toString().equals(raw)) {
                return id;
            }
        } catch (IllegalArgumentException invalid) {
            // 启动错误只说明配置项，避免泄露传入值。
        }
        throw new IllegalStateException("KB_SYSTEM_ADMIN 必须为规范小写 UUID");
    }

    static KbLocalSettings development(Environment environment) {
        int browserPort = port(environment, BROWSER_PORT, 5173, 1);
        int pythonPort = port(environment, PYTHON_PORT, 8000, 1);
        String directory = value(environment, RUNTIME_DIRECTORY);
        String file = value(environment, REGISTRY_FILE);
        if (directory == null || directory.isBlank() || file == null || file.isBlank()) {
            throw new IllegalStateException("缺少 Java 私有运行目录或凭据登记路径");
        }
        try {
            return new KbLocalSettings(browserPort, pythonPort, Path.of(directory), Path.of(file),
                    environment.containsProperty(SYSTEM_ADMIN));
        } catch (InvalidPathException invalid) {
            throw new IllegalStateException("Java 私有运行目录或凭据登记路径格式无效");
        }
    }

    private static int port(Environment environment, String key, int fallback, int minimum) {
        String raw = value(environment, key);
        if (raw == null) {
            return fallback;
        }
        int port;
        try {
            port = Integer.parseInt(raw.strip());
        } catch (NumberFormatException invalid) {
            throw new IllegalStateException("端口配置无效：" + key);
        }
        if (port < minimum || port > 65_535) {
            throw new IllegalStateException("端口配置超出有效范围：" + key);
        }
        return port;
    }

    private static String value(Environment environment, String key) {
        try {
            return environment.getProperty(key);
        } catch (IllegalArgumentException invalid) {
            throw new IllegalStateException("无法读取 Java 本机配置：" + key);
        }
    }
}
