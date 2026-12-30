package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.ChannelCenter.State;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/** 仅使用虚构的配置和引用名，不需要本机账号、环境变量或网络连接。 */
class ChannelCenterTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private State state = State.empty();

    @Test
    void switchesDefaultsAndPromotesTheOldestEnabledAlternativeWithinEachKind() {
        change("POST", "sms", null, sms().put("enabled", false));
        String first = state.sms().get(0).id();
        assertThat(state.sms().get(0).primary()).isFalse();
        rejects(422, () -> change("PUT", "sms", first, action("default")));
        change("PUT", "sms", first, action("enable"));
        assertThat(state.sms().get(0).primary()).isTrue();

        change("POST", "mail", null, mail());
        var originalMail = state.mail();
        change("POST", "sms", null, tencent());
        String second = state.sms().get(1).id();
        assertThat(state.sms().get(1).primary()).isFalse();
        change("PUT", "sms", second, action("default"));
        assertThat(state.sms().get(0).primary()).isFalse();
        assertThat(state.sms().get(1).primary()).isTrue();
        change("PUT", "sms", second, action("disable"));
        assertThat(state.sms().get(0).primary()).isTrue();
        assertThat(state.sms().get(1).enabled()).isFalse();
        change("PUT", "sms", second, action("enable"));
        change("DELETE", "sms", first, null);
        assertThat(state.sms().get(0).id()).isEqualTo(second);
        assertThat(state.sms().get(0).primary()).isTrue();
        change("DELETE", "sms", second, null);
        assertThat(state.sms()).isEmpty();
        assertThat(state.mail()).isEqualTo(originalMail);
    }

    @Test
    void replacesMailSettingsWithoutChangingIdentityOrAcceptingCallerSuppliedIds() {
        change("POST", "mail", null, mail());
        String id = state.mail().get(0).id();
        change("POST", "mail", null, mail().put("name", "备用").put("primary", true));
        assertThat(state.mail().get(0).primary()).isFalse();
        change("PUT", "mail", id, mail().put("tls", "STARTTLS").put("port", 587).put("primary", true));
        assertThat(state.mail().get(0).id()).isEqualTo(id);
        assertThat(state.mail().get(0).port()).isEqualTo(587);
        assertThat(state.mail().get(0).primary()).isTrue();
        assertThat(state.mail().get(1).primary()).isFalse();
        rejects(422, () -> change("PUT", "mail", id, mail().put("id", id)));
        rejects(422, () -> change("POST", "mail", null, mail().put("id", id)));
        rejects(404, () -> change("PUT", "sms", id, action("disable")));
        rejects(404, () -> change("DELETE", "mail", "invalid", null));
        rejects(404, () -> change("DELETE", "mail", null, null));
        rejects(404, () -> change("POST", "mail", id, mail()));
        rejects(404, () -> change("POST", "other", null, mail()));
        rejects(422, () -> change("PUT", "mail", id, action("send")));
        rejects(422, () -> change("PUT", "mail", id, action("default").put("extra", true)));
    }

    @Test
    void concealsUnlicensedConfigurationAndRedactsDiagnosticStrings() {
        change("POST", "sms", null, sms());
        change("POST", "mail", null, mail());
        JsonNode smsOnly = JSON.valueToTree(ChannelCenter.view(state, true, false));
        assertThat(smsOnly.has("mail")).isFalse();
        assertThat(smsOnly.at("/sms/0/templateId").asText()).isEqualTo("SMS_10001");
        JsonNode mailOnly = JSON.valueToTree(ChannelCenter.view(state, false, true));
        assertThat(mailOnly.has("sms")).isFalse();
        assertThat(mailOnly.at("/mail/0/host").asText()).isEqualTo("smtp.example.com");
        assertThat(JSON.valueToTree(ChannelCenter.view(state, false, false)).isEmpty()).isTrue();
        assertThat(JSON.valueToTree(ChannelCenter.view(state, true, true)).equals(JSON.valueToTree(state))).isTrue();
        assertThat(state.toString()).doesNotContain("KB_MAIL", "KB_SMS", "smtp.example.com", "设备");
    }

    @Test
    void enforcesNameUniquenessWithinEachKindAndCapsConfigurationCounts() {
        change("POST", "sms", null, sms().put("name", "设备A"));
        change("POST", "mail", null, mail().put("name", "设备A"));
        rejects(409, () -> change("POST", "sms", null, sms().put("name", "设备ａ")));
        rejects(422, () -> change("POST", "sms", null, sms().put("name", " 名称")));
        rejects(422, () -> change("POST", "sms", null, sms().put("name", "设备\u200b")));
        for (int i = 1; i < 32; i++) {
            change("POST", "sms", null, sms().put("name", "设备" + i));
        }
        rejects(409, () -> change("POST", "sms", null, sms()));
        assertThat(state.sms()).hasSize(32);
    }

    @Test
    void enforcesVendorSpecificTemplateAndApplicationNumbers() {
        for (var bad : List.of(sms().put("signature", "【已加括号】"), sms().put("signature", "\n"),
                sms().put("appId", "100"), sms().put("templateId", "1000"), sms().put("provider", "OTHER"),
                tencent().put("templateId", "SMS_1"), tencent().put("appId", ""), tencent().put("appId", "-10"),
                tencent().put("templateId", "0"), sms().put("enabled", false).put("primary", true))) {
            rejects(422, () -> change("POST", "sms", null, bad));
        }
    }

    @Test
    void rejectsInsecureTransportMisconfiguredServersAndHeaderInjection() {
        for (String host : List.of("localhost", "127.0.0.1", "[::1]", "x..example.com", "smtp.example.com:25",
                "-test.example.com", "test-.example.com", "https://smtp.example.com", "user@smtp.example.com")) {
            rejects(422, () -> change("POST", "mail", null, mail().put("host", host)));
        }
        for (String address : List.of("no-domain", " @example.com", "a@b@c.test", ".a@example.com",
                "a.@example.com", "test..test@example.com", "a@example.com\r\nBcc: b@example.com")) {
            rejects(422, () -> change("POST", "mail", null, mail().put("from", address)));
        }
        for (var bad : List.of(mail().put("sender", "发件人\r\nCc: test"), mail().put("sender", "a\u2028b"),
                mail().put("sender", "<test@example.com>"), mail().put("tls", "PLAIN"), mail().put("port", 587),
                mail().put("port", 0), mail().put("port", 65536), mail().put("tls", "STARTTLS"),
                mail().put("port", "465"), mail().put("port", 465.0))) {
            rejects(422, () -> change("POST", "mail", null, bad));
        }
        change("POST", "mail", null, mail().put("port", 2465));
        assertThat(state.mail()).hasSize(1);
    }

    @Test
    void acceptsOnlyPairedVariableNamesWithoutValuesOrExtraFields() {
        for (String wrong : List.of("", "PATH", "KB_SMS_", "KB_SMS__EXTRA", "KB_SMS_1", "KB_SMS_ENV ",
                "KB_SMS_ACCESS", "KB_SMS_lower", "KB_MAIL_TOKEN", "KB_SMS_TOKEN=VALUE",
                "KB_SMS_" + "V".repeat(58))) {
            rejects(422, () -> change("POST", "sms", null, sms().put("secretRef", wrong)));
        }
        rejects(422, () -> change("POST", "sms", null, sms().put("secret", "dummy")));
        rejects(422, () -> change("POST", "mail", null, mail().put("password", "dummy")));
        rejects(422, () -> change("POST", "mail", null, mail().put("usernameRef", "KB_MAIL_PASSWORD")));
        rejects(422, () -> change("POST", "mail", null, mail().put("passwordRef", "KB_MAIL_FOO__BAR")));
        rejects(422, () -> change("POST", "mail", null, mail().without("passwordRef")));
        assertThat(state).isEqualTo(State.empty());
    }

    @Test
    void rejectsDamagedSnapshotsWithoutSilentlyNormalizingDefaults() {
        change("POST", "sms", null, sms());
        change("POST", "sms", null, tencent());
        var first = state.sms().get(0);
        var second = state.sms().get(1);
        rejects(422, () -> ChannelCenter.validate(new State(List.of(first.flags(true, false)), List.of())));
        rejects(422, () -> ChannelCenter.validate(new State(List.of(first.flags(false, true)), List.of())));
        rejects(422, () -> ChannelCenter.validate(new State(List.of(first, second.flags(true, true)), List.of())));
        rejects(422, () -> ChannelCenter.validate(new State(List.of(first, first), List.of())));
        ObjectNode changed = JSON.valueToTree(first);
        rejects(422, () -> ChannelCenter.validate(new State(List.of(SystemService.parse(
                changed.put("id", "not-a-uuid"), ChannelCenter.Sms.class)), List.of())));
    }

    private void change(String method, String section, String id, JsonNode body) {
        State changed = ChannelCenter.change(state, method, section, id, body);
        State restored = SystemService.parse(JSON.valueToTree(changed), State.class);
        ChannelCenter.validate(restored);
        assertThat(restored).isEqualTo(changed);
        state = restored;
    }

    private static ObjectNode sms() {
        return JSON.createObjectNode().put("name", "设备提醒").put("provider", "ALIYUN")
                .put("signature", "设备服务").put("templateId", "SMS_10001").put("appId", "")
                .put("accessKeyRef", "KB_SMS_ACCESS").put("secretRef", "KB_SMS_SECRET")
                .put("enabled", true).put("primary", false);
    }

    private static ObjectNode tencent() {
        return sms().put("name", "备用").put("provider", "TENCENT").put("templateId", "102").put("appId", "203");
    }

    private static ObjectNode mail() {
        return JSON.createObjectNode().put("name", "设备邮件").put("host", "smtp.example.com").put("port", 465)
                .put("tls", "SSL").put("sender", "设备服务").put("from", "notify@example.com")
                .put("usernameRef", "KB_MAIL_USER").put("passwordRef", "KB_MAIL_PASSWORD")
                .put("enabled", true).put("primary", false);
    }

    private static ObjectNode action(String name) {
        return JSON.createObjectNode().put("action", name);
    }

    private static void rejects(int status, ThrowingCallable call) {
        assertThatThrownBy(call).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }
}
