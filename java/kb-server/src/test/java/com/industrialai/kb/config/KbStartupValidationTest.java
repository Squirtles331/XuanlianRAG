package com.industrialai.kb.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.api.Assertions.catchThrowable;

import java.net.InetAddress;
import java.nio.file.Path;

import com.industrialai.kb.KbApplication;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.mock.env.MockEnvironment;

@ExtendWith(OutputCaptureExtension.class)
class KbStartupValidationTest {

    private static final String PRIVATE_VALUE = "synthetic-invalid-config";

    @ParameterizedTest
    @ValueSource(strings = {"KB_DEV_ENABLED", "server.port", "KB_SYSTEM_ADMIN"})
    void rejectsMalformedStartupConfigurationWithAValueFreeError(String key) {
        var environment = new MockEnvironment().withProperty(key, PRIVATE_VALUE);
        var failure = catchThrowable(() -> LoopbackConfiguration.requireDevelopmentMode(environment));
        assertThat(failure instanceof IllegalStateException).as("fixed startup refusal for %s", key).isTrue();
        assertThat(failure.getCause()).isNull();
        assertThat(failure.getMessage()).doesNotContain(PRIVATE_VALUE);
    }

    @ParameterizedTest
    @ValueSource(strings = {"KB_DEV_ENABLED", "server.port", "KB_SYSTEM_ADMIN"})
    void actualStartupDoesNotLogMalformedSettingValue(String key, CapturedOutput output) {
        assertThatThrownBy(() -> KbApplication.main(new String[]{
                "--spring.main.banner-mode=off", "--" + key + "=" + PRIVATE_VALUE}))
                .isInstanceOf(IllegalStateException.class).hasNoCause();
        assertThat(output.getAll()).doesNotContain(PRIVATE_VALUE);
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "false", "synthetic-invalid-config", "1-1-1-1-1", "AAAAAAAA-1111-2222-3333-444444444444"})
    void rejectsInvalidAdminSubjectEvenInDevelopment(String raw) {
        var environment = new MockEnvironment().withProperty("KB_DEV_ENABLED", "true")
                .withProperty("KB_SYSTEM_ADMIN", raw);
        environment.setActiveProfiles("dev");
        assertThatThrownBy(() -> LoopbackConfiguration.requireDevelopmentMode(environment))
                .isInstanceOf(IllegalStateException.class).hasMessage("KB_SYSTEM_ADMIN 必须为规范小写 UUID")
                .hasNoCause();
    }

    @Test
    void appliesDefaultPortsWithoutRequiringARegistryWhenDisabled() throws Exception {
        var environment = new MockEnvironment();
        var server = new TomcatServletWebServerFactory();
        server.setAddress(InetAddress.getByAddress(new byte[4]));
        new LoopbackConfiguration().loopbackBinding(environment).customize(server);
        assertThat(server.getAddress().getHostAddress()).isEqualTo("127.0.0.1");

        var settings = KbLocalSettings.development(developmentSettings());
        assertThat(settings.browserPort).isEqualTo(5173);
        assertThat(settings.pythonPort).isEqualTo(8000);
        assertThat(settings.registryFile.getParent()).isEqualTo(settings.runtimeDirectory);
    }

    @Test
    void acceptsExplicitDevelopmentPortsAndAnEphemeralJavaListener() {
        var environment = developmentSettings().withProperty("KB_DEV_ENABLED", "TRUE")
                .withProperty("server.port", "0").withProperty("KB_BROWSER_PORT", "65001")
                .withProperty("KB_PYTHON_PORT", "65535");
        environment.setActiveProfiles("dev");
        LoopbackConfiguration.requireDevelopmentMode(environment);
        var settings = KbLocalSettings.development(environment);
        assertThat(settings.browserPort).isEqualTo(65001);
        assertThat(settings.pythonPort).isEqualTo(65_535);
    }

    @ParameterizedTest
    @ValueSource(strings = {"prod", "production"})
    void refusesAnEnabledDevelopmentSliceMixedWithProduction(String productionProfile) {
        var environment = new MockEnvironment().withProperty("KB_DEV_ENABLED", "true");
        environment.setActiveProfiles("dev", productionProfile);
        assertThatThrownBy(() -> LoopbackConfiguration.requireDevelopmentMode(environment))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("dev profile").hasNoCause();
    }

    @Test
    void requiresExplicitDevelopmentAndForbidsASeparateManagementPort() {
        var enabled = new MockEnvironment().withProperty("KB_DEV_ENABLED", "true");
        assertThatThrownBy(() -> LoopbackConfiguration.requireDevelopmentMode(enabled))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("dev profile");
        var separate = new MockEnvironment().withProperty("management.server.port", "0");
        assertThatThrownBy(() -> LoopbackConfiguration.requireDevelopmentMode(separate))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("共用环回监听");
    }

    @ParameterizedTest
    @CsvSource({
        "KB_BROWSER_PORT, 0", "KB_PYTHON_PORT, 65536",
        "KB_BROWSER_PORT, synthetic-invalid-config", "KB_PYTHON_PORT, synthetic-invalid-config"
    })
    void rejectsInvalidDevelopmentPortsWithoutTheConfiguredValue(String key, String value) {
        var environment = developmentSettings().withProperty(key, value);
        assertThatThrownBy(() -> KbLocalSettings.development(environment))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining(key)
                .hasMessageNotContaining(PRIVATE_VALUE).hasNoCause();
    }

    @ParameterizedTest
    @ValueSource(strings = {"KB_JAVA_RUNTIME_DIR", "KB_JAVA_REGISTRY_FILE"})
    void checksRequiredPathsAndMasksInvalidPathSyntax(String key) {
        var missing = developmentSettings().withProperty(key, " ");
        assertThatThrownBy(() -> KbLocalSettings.development(missing))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("缺少").hasNoCause();
        var invalid = developmentSettings().withProperty(key, PRIVATE_VALUE + '\0');
        assertThatThrownBy(() -> KbLocalSettings.development(invalid))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("路径")
                .hasMessageNotContaining(PRIVATE_VALUE).hasNoCause();
    }

    @Test
    void stillRefusesARegistryOutsideItsPrivateDirectoryWithoutShowingThePath() {
        var settings = KbLocalSettings.development(developmentSettings().withProperty(
                "KB_JAVA_REGISTRY_FILE", Path.of("target").toAbsolutePath().resolve(PRIVATE_VALUE).toString()));
        assertThatThrownBy(() -> new KbDevConfiguration().devAccess(settings))
                .isInstanceOf(IllegalStateException.class).hasMessageContaining("凭据登记")
                .hasMessageNotContaining(PRIVATE_VALUE).hasNoCause();
    }

    private static MockEnvironment developmentSettings() {
        var directory = Path.of("target", "synthetic-config").toAbsolutePath();
        return new MockEnvironment()
                .withProperty("KB_JAVA_RUNTIME_DIR", directory.toString())
                .withProperty("KB_JAVA_REGISTRY_FILE", directory.resolve("synthetic.json").toString());
    }
}
