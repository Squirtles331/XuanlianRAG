package com.industrialai.kb.config;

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
    KbLocalSettings localSettings(Environment environment) {
        return KbLocalSettings.development(environment);
    }

    @Bean(destroyMethod = "close")
    DevAccess devAccess(KbLocalSettings settings) {
        try {
            return new DevAccess(settings.runtimeDirectory, settings.registryFile, Clock.systemUTC(),
                    settings.systemEnabled);
        } catch (RuntimeException invalid) {
            throw new IllegalStateException("本地 Java 凭据登记的位置、权限或格式无效");
        }
    }

    @Bean(destroyMethod = "close")
    PythonClient pythonClient(KbLocalSettings settings) {
        return new PythonClient(settings.pythonPort);
    }

    @Bean
    KbRequestReader kbRequestReader(KbLocalSettings settings, @Qualifier("validator") Validator validator) {
        return new KbRequestReader(settings.browserPort, validator);
    }

    @Bean
    KbService kbService(DevAccess access, PythonClient client) {
        return new DefaultKbService(access, client);
    }
}
