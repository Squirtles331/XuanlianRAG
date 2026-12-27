package com.industrialai.kb;

import java.time.Clock;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;

/**
 * 装配获批准的本机开发切片。
 *
 * <p>只有 dev profile 和显式开关才能注册业务组件。登记文件来自服务端配置，
 * 启动时验证可用性。端口可由本机操作者调整，主机始终是 IPv4 环回。
 */
@Configuration(proxyBeanMethods = false)
@Profile(KbLocalSettings.DEV_PROFILE)
@ConditionalOnProperty(name = KbLocalSettings.DEV_ENABLED, havingValue = "true")
class KbDevConfiguration {

    @Bean
    KbLocalSettings localSettings(Environment environment) {
        return KbLocalSettings.development(environment);
    }

    @Bean
    DevAccess devAccess(KbLocalSettings settings) {
        try {
            return new DevAccess(new PrivateRegistry(settings.runtimeDirectory, settings.registryFile), Clock.systemUTC());
        } catch (RuntimeException invalid) {
            throw new IllegalStateException("本地 Java 凭据登记的位置、权限或格式无效");
        }
    }

    @Bean(destroyMethod = "close")
    PythonClient pythonClient(KbLocalSettings settings) {
        return new PythonClient(settings.pythonPort);
    }
}
