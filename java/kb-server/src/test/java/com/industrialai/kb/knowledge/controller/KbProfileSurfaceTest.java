package com.industrialai.kb.knowledge.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.LinkedHashMap;

import com.industrialai.kb.KbApplication;
import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.client.PythonClient;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.boot.actuate.endpoint.web.WebEndpointsSupplier;
import org.springframework.boot.test.context.ConfigDataApplicationContextInitializer;
import org.springframework.boot.test.context.runner.WebApplicationContextRunner;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.env.SystemEnvironmentPropertySource;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

/** 验证业务装配门禁和关闭状态下的健康探针。 */
@ExtendWith(OutputCaptureExtension.class)
class KbProfileSurfaceTest {

    private static final String PRIVATE_SETTING = "synthetic-surface-private-config";
    private static final String DEV_ENABLED = "KB_DEV_ENABLED";

    @ParameterizedTest(name = "profiles [{0}], dev enabled [{1}]")
    @CsvSource({"'',", "dev,", "dev,false", "prod,false", "'dev,production',false"})
    void keepsOnlyMinimalHealthWhileBusinessIsDisabled(String profiles, String enabled) {
        var runner = new WebApplicationContextRunner()
                .withInitializer(context -> {
                    if (enabled == null) {
                        isolateMissingSwitch(context.getEnvironment());
                    }
                })
                .withInitializer(new ConfigDataApplicationContextInitializer())
                .withUserConfiguration(KbApplication.class)
                .withPropertyValues("spring.profiles.active=" + profiles);
        if (enabled != null) {
            runner = runner.withPropertyValues("KB_DEV_ENABLED=" + enabled);
        }
        runner.run(context -> {
            assertThat(context.getEnvironment().getProperty(DEV_ENABLED)).isEqualTo(enabled);
            assertThat(context).doesNotHaveBean(SessionController.class).doesNotHaveBean(SpaceController.class)
                    .doesNotHaveBean(SettingsController.class).doesNotHaveBean(KbEndpoint.class).doesNotHaveBean(DevAccess.class)
                    .doesNotHaveBean(PythonClient.class);
            var mappings = context.getBean("requestMappingHandlerMapping", RequestMappingHandlerMapping.class);
            assertThat(mappings.getHandlerMethods()).isNotEmpty();
            mappings.getHandlerMethods().keySet().forEach(mapping ->
                    assertThat(mapping.getPatternValues()).containsExactly("/error"));
            assertThat(context.getBean(WebEndpointsSupplier.class).getEndpoints())
                    .extracting(endpoint -> endpoint.getEndpointId().toString()).containsExactly("health");

            var mvc = MockMvcBuilders.webAppContextSetup(context.getSourceApplicationContext()).build();
            mvc.perform(get("/api/v1/kb/knowledge-spaces")).andExpect(status().isNotFound())
                    .andExpect(content().string(""));
            mvc.perform(get("/actuator")).andExpect(status().isNotFound()).andExpect(content().string(""));
            mvc.perform(get("/actuator/health")).andExpect(status().isOk())
                    .andExpect(content().string("{\"status\":\"UP\"}"));
        });
    }

    /**
     * 缺省用例必须看不到宿主开关，不能用显式 false 代替缺省。
     * <p>只在当前上下文替换含开关的宿主属性源，保留应用配置和其他属性。
     * <p>仅修改副本，避免影响并行测试或进程配置。
     */
    private static void isolateMissingSwitch(ConfigurableEnvironment environment) {
        var sources = environment.getPropertySources();
        if (environment.getSystemEnvironment().containsKey(DEV_ENABLED)) {
            var variables = new LinkedHashMap<>(environment.getSystemEnvironment());
            variables.keySet().removeIf(DEV_ENABLED::equalsIgnoreCase);
            String name = StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME;
            sources.replace(name, new SystemEnvironmentPropertySource(name, variables));
        }
        if (environment.getSystemProperties().containsKey(DEV_ENABLED)) {
            var properties = new LinkedHashMap<>(environment.getSystemProperties());
            properties.remove(DEV_ENABLED);
            String name = StandardEnvironment.SYSTEM_PROPERTIES_PROPERTY_SOURCE_NAME;
            sources.replace(name, new MapPropertySource(name, properties));
        }
    }

    @ParameterizedTest(name = "enabled startup refused with profiles [{0}]")
    @CsvSource({"''", "prod", "'dev,prod'", "'dev,production'"})
    void rejectsEnabledStartupBeforeRegistryInitialization(String profiles, CapturedOutput output) {
        assertThatThrownBy(() -> KbApplication.main(new String[]{
                "--spring.main.banner-mode=off", "--spring.profiles.active=" + profiles, "--KB_DEV_ENABLED=true",
                "--KB_JAVA_RUNTIME_DIR=" + PRIVATE_SETTING, "--KB_JAVA_REGISTRY_FILE=" + PRIVATE_SETTING
        })).isExactlyInstanceOf(IllegalStateException.class).hasNoCause()
                .hasMessage("知识库业务要求显式 dev profile，且不可与生产 profile 并用");
        assertThat(output.getAll()).doesNotContain(PRIVATE_SETTING, "Tomcat started");
    }
}
