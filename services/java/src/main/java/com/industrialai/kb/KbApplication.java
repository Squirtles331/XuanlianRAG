package com.industrialai.kb;

import java.net.InetAddress;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.event.ApplicationEnvironmentPreparedEvent;
import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.boot.web.servlet.server.ConfigurableServletWebServerFactory;
import org.springframework.context.ApplicationListener;
import org.springframework.context.annotation.Bean;
import org.springframework.core.Ordered;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;

/**
 * 启动本地知识库 BFF。
 *
 * <p>业务只能在显式开发模式下启动。无论应用配置的监听地址如何，主服务都绑定 IPv4 环回。
 * <p>生产与开发开关冲突时，在创建 Web 服务前拒绝启动。
 */
@SpringBootApplication
public class KbApplication {

    public static void main(String[] args) {
        SpringApplication app = new SpringApplication(KbApplication.class);
        app.addListeners((ApplicationListener<ApplicationEnvironmentPreparedEvent>) event ->
                requireDevelopmentMode(event.getEnvironment()));
        app.run(args);
    }

    static void requireDevelopmentMode(Environment environment) {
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
