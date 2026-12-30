package com.industrialai.kb.config;

import java.net.InetAddress;

import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.boot.web.servlet.server.ConfigurableServletWebServerFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.core.env.Environment;

/** 强制主服务和探针共用本机 IPv4 环回监听，禁止开发开关混入生产环境。 */
@Configuration(proxyBeanMethods = false)
public class LoopbackConfiguration {

    public static void requireDevelopmentMode(Environment environment) {
        KbLocalSettings.validateStartup(environment);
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
