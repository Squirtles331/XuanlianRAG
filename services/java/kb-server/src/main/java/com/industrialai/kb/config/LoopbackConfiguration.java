package com.industrialai.kb.config;

import java.net.InetAddress;

import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.boot.web.servlet.server.ConfigurableServletWebServerFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;

/** 强制主服务和探针共用本机 IPv4 环回监听，禁止开发开关混入生产环境。 */
@Configuration(proxyBeanMethods = false)
public class LoopbackConfiguration {

    public static void requireDevelopmentMode(Environment environment) {
        if (environment.getProperty("KB_DEV_ENABLED", Boolean.class, false)
                && !environment.acceptsProfiles(Profiles.of("dev & !prod & !production"))) {
            throw new IllegalStateException("知识库业务要求显式 dev profile，且不可与生产 profile 并用");
        }
        if (environment.containsProperty("management.server.port")) {
            throw new IllegalStateException("健康探针须与 Java 服务共用环回监听");
        }
    }

    @Bean
    LoopbackBinding loopbackBinding(Environment environment) {
        requireDevelopmentMode(environment);
        return new LoopbackBinding();
    }

    static final class LoopbackBinding
            implements WebServerFactoryCustomizer<ConfigurableServletWebServerFactory>, Ordered {

        @Override
        public int getOrder() {
            return Ordered.LOWEST_PRECEDENCE;
        }

        @Override
        public void customize(ConfigurableServletWebServerFactory factory) {
            try {
                factory.setAddress(InetAddress.getByAddress(new byte[]{127, 0, 0, 1}));
            } catch (java.net.UnknownHostException impossible) {
                throw new IllegalStateException("无法设置本地监听", impossible);
            }
        }
    }
}
