package com.industrialai.kb;

import java.util.Arrays;

import com.industrialai.kb.config.LoopbackConfiguration;
import com.industrialai.kb.report.AccessReportCommand;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.event.ApplicationEnvironmentPreparedEvent;
import org.springframework.context.ApplicationListener;
import top.continew.starter.core.autoconfigure.threadpool.ThreadPoolAutoConfiguration;

/** 主入口在建立 Web 服务前校验开发环境。上游请求只使用自有的有界执行器。 */
@SpringBootApplication(exclude = ThreadPoolAutoConfiguration.class)
public class KbApplication {

    public static void main(String[] args) {
        if (args.length > 0 && args[0].equals("access-report")) {
            int status = AccessReportCommand.run(Arrays.copyOfRange(args, 1, args.length), System.err);
            if (status != 0) {
                System.exit(status);
            }
            return;
        }
        SpringApplication app = new SpringApplication(KbApplication.class);
        app.addListeners((ApplicationListener<ApplicationEnvironmentPreparedEvent>) event ->
                LoopbackConfiguration.requireDevelopmentMode(event.getEnvironment()));
        app.run(args);
    }
}
