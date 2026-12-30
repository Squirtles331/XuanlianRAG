package com.industrialai.kb;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.math.BigInteger;

import com.industrialai.kb.config.LoopbackConfiguration;
import com.industrialai.kb.knowledge.model.req.SettingsRequest;
import com.industrialai.kb.knowledge.service.KbService;
import com.industrialai.kb.system.SystemService;
import jakarta.validation.Validator;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;
import top.continew.starter.core.autoconfigure.application.ApplicationProperties;
import top.continew.starter.core.autoconfigure.threadpool.ThreadPoolAutoConfiguration;
import top.continew.starter.validation.autoconfigure.ValidationAutoConfiguration;

/** 验证聚合工程的自动装配、类路径资源和默认关闭的开发门禁。 */
@SpringBootTest(properties = "KB_DEV_ENABLED=false")
class KbDefaultsTest {

    @Autowired
    private ApplicationContext context;

    @Test
    void loadsStarterMetadataAndFailFastValidationWithoutExtraThreadPool() {
        assertThat(context.getBean(ApplicationProperties.class).getId()).isEqualTo("kb-bff");
        assertThat(context.getBeansOfType(ThreadPoolAutoConfiguration.class)).isEmpty();
        assertThat(context.getBeansOfType(ValidationAutoConfiguration.class)).hasSize(1);
        Validator validator = context.getBean("validator", Validator.class);
        var invalid = new SettingsRequest(BigInteger.ZERO, BigInteger.ZERO);
        assertThat(validator.validate(invalid)).hasSize(1);
    }

    @Test
    void packagesBothResourcesButRegistersNoBusinessRoutesByDefault() {
        assertThat(getClass().getResource("/openapi.yaml")).isNotNull();
        assertThat(getClass().getResource("/private-registry.ps1")).isNotNull();
        assertThat(context.getBeansOfType(KbService.class)).isEmpty();
        assertThat(context.getBeansOfType(SystemService.class)).isEmpty();
        var routes = context.getBean("requestMappingHandlerMapping", RequestMappingHandlerMapping.class);
        assertThat(routes.getHandlerMethods().keySet().stream()
                .flatMap(mapping -> mapping.getPatternValues().stream()))
                .noneMatch(path -> path.startsWith("/api/v1/kb") || path.startsWith("/api/v1/system")
                        || path.startsWith("/system"));
    }

    @Test
    void refusesProductionProfilesAndSeparateManagementPorts() {
        var environment = new MockEnvironment().withProperty("KB_DEV_ENABLED", "true");
        for (String profile : new String[]{"prod", "production"}) {
            environment.setActiveProfiles("dev", profile);
            assertThatThrownBy(() -> LoopbackConfiguration.requireDevelopmentMode(environment))
                    .isInstanceOf(IllegalStateException.class);
        }
        environment.setActiveProfiles("dev");
        LoopbackConfiguration.requireDevelopmentMode(environment);
        environment.setProperty("management.server.port", "9090");
        assertThatThrownBy(() -> LoopbackConfiguration.requireDevelopmentMode(environment))
                .isInstanceOf(IllegalStateException.class);
    }
}
