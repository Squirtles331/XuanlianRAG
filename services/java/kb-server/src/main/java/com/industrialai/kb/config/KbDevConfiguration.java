package com.industrialai.kb.config;

import java.nio.file.Path;
import java.time.Clock;

import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.client.PythonClient;
import com.industrialai.kb.knowledge.service.KbService;
import com.industrialai.kb.knowledge.service.impl.DefaultKbService;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import com.industrialai.kb.knowledge.validation.KbRequestReader;
import jakarta.validation.Validator;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/**
 * 装配获批准的本机开发切片。
 *
 * <p>只有 dev profile 和显式开关才能注册业务组件。登记文件来自服务端配置，
 * 启动时验证可用性。端口可由本机操作者调整，主机始终是 IPv4 环回。
 */
@Configuration(proxyBeanMethods = false)
@KbDevelopment
class KbDevConfiguration {

    @Bean
    DevAccess devAccess(Environment environment) {
        String directory = environment.getProperty("KB_JAVA_RUNTIME_DIR");
        String file = environment.getProperty("KB_JAVA_REGISTRY_FILE");
        if (directory == null || directory.isBlank() || file == null || file.isBlank()) {
            throw new IllegalStateException("缺少 Java 私有运行目录或凭据登记路径");
        }
        try {
            return new DevAccess(Path.of(directory), Path.of(file), Clock.systemUTC());
        } catch (RuntimeException invalid) {
            throw new IllegalStateException("本地 Java 凭据登记的位置、权限或格式无效");
        }
    }

    @Bean(destroyMethod = "close")
    PythonClient pythonClient(Environment environment) {
        return new PythonClient(port(environment, "KB_PYTHON_PORT", 8000));
    }

    @Bean
    KbRequestReader kbRequestReader(Environment environment, @Qualifier("validator") Validator validator) {
        return new KbRequestReader(port(environment, "KB_BROWSER_PORT", 5173), validator);
    }

    @Bean
    KbService kbService(DevAccess access, PythonClient client) {
        return new DefaultKbService(access, client);
    }

    private static int port(Environment env, String key, int fallback) {
        int port = env.getProperty(key, Integer.class, fallback);
        if (port < 1 || port > 65_535) {
            throw new IllegalStateException("开发配置端口超出有效范围");
        }
        return port;
    }
}
