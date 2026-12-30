package com.industrialai.kb;

import com.industrialai.kb.config.LoopbackConfiguration;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.event.ApplicationEnvironmentPreparedEvent;
import org.springframework.context.ApplicationListener;
import top.continew.starter.core.autoconfigure.threadpool.ThreadPoolAutoConfiguration;

/** 主入口在建立 Web 服务前校验开发环境。上游请求只使用自有的有界执行器。 */
@SpringBootApplication(exclude = ThreadPoolAutoConfiguration.class)
public class KbApplication {

    public static void main(String[] args) {
        SpringApplication app = new SpringApplication(KbApplication.class);
        app.addListeners((ApplicationListener<ApplicationEnvironmentPreparedEvent>) event ->
                LoopbackConfiguration.requireDevelopmentMode(event.getEnvironment()));
        app.run(args);
    }
}
