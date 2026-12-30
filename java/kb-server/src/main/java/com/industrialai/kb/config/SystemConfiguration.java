package com.industrialai.kb.config;

import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import com.industrialai.kb.system.LocalSystemStore;
import com.industrialai.kb.system.SystemService;
import com.industrialai.kb.system.SystemTaskRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/** 显式指定已登记的管理员后才创建私有存储。知识库原有模式不产生任何管理文件。 */
@Configuration(proxyBeanMethods = false)
@KbDevelopment
@ConditionalOnProperty(name = KbLocalSettings.SYSTEM_ADMIN)
class SystemConfiguration {

    @Bean(destroyMethod = "close")
    LocalSystemStore systemStore(KbLocalSettings settings, Environment environment, DevAccess access) {
        if (!access.registered(KbLocalSettings.systemAdmin(environment))) {
            throw new IllegalStateException("本机管理员未登记");
        }
        return new LocalSystemStore(settings.runtimeDirectory, settings.registryFile);
    }

    @Bean
    SystemService systemService(LocalSystemStore store, Environment environment) {
        return new SystemService(store, KbLocalSettings.systemAdmin(environment));
    }

    @Bean(destroyMethod = "close")
    SystemTaskRunner systemTaskRunner(SystemService service) {
        return new SystemTaskRunner(service);
    }
}
