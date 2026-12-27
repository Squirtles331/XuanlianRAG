package com.industrialai.kb;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.boot.actuate.endpoint.web.WebEndpointsSupplier;
import org.springframework.boot.test.context.ConfigDataApplicationContextInitializer;
import org.springframework.boot.test.context.runner.WebApplicationContextRunner;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

/** 验证业务装配门禁和关闭状态下的健康探针。 */
@ExtendWith(OutputCaptureExtension.class)
class KbProfileSurfaceTest {

    private static final String PRIVATE_SETTING = "synthetic-surface-private-config";

    @ParameterizedTest(name = "profiles [{0}], dev enabled [{1}]")
    @CsvSource({"'',", "dev,", "dev,false", "prod,false", "'dev,production',false"})
    void keepsOnlyMinimalHealthWhileBusinessIsDisabled(String profiles, String enabled) {
        var runner = new WebApplicationContextRunner()
                .withInitializer(new ConfigDataApplicationContextInitializer())
                .withUserConfiguration(KbApplication.class)
                .withPropertyValues("spring.profiles.active=" + profiles);
        if (enabled != null) {
            runner = runner.withPropertyValues("KB_DEV_ENABLED=" + enabled);
        }
        runner.run(context -> {
            assertThat(context).doesNotHaveBean(KbController.class).doesNotHaveBean(DevAccess.class)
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
