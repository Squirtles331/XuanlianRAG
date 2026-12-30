package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 每个管理空间独立维护短信、邮件配置和各自的默认项。
 * 只存环境变量引用名，不查询环境、解析域名或连接服务商。
 */
final class ChannelCenter {
    private static final int LIMIT = 32;
    private static final Pattern REF = Pattern.compile("[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*");
    private static final Pattern DOMAIN_LABEL = Pattern.compile("[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?");
    private static final Pattern ADDRESS_USER = Pattern.compile("[A-Za-z0-9_+.-]{1,64}");

    private ChannelCenter() {
    }

    record State(List<Sms> sms, List<Mail> mail) {
        State {
            sms = List.copyOf(sms);
            mail = List.copyOf(mail);
        }

        static State empty() {
            return new State(List.of(), List.of());
        }
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    record View(List<Sms> sms, List<Mail> mail) {
    }

    static View view(State state, boolean smsAllowed, boolean mailAllowed) {
        return new View(smsAllowed ? state.sms() : null, mailAllowed ? state.mail() : null);
    }

    private interface Channel<T extends Channel<T>> {
        String id();
        String name();
        boolean enabled();
        boolean primary();
        T flags(boolean enabled, boolean primary);
        void check();
    }

    record Sms(String id, String name, String provider, String signature, String templateId, String appId,
            String accessKeyRef, String secretRef, boolean enabled, boolean primary) implements Channel<Sms> {
        @Override
        public Sms flags(boolean active, boolean preferred) {
            return new Sms(id, name, provider, signature, templateId, appId, accessKeyRef, secretRef, active, preferred);
        }

        @Override
        public void check() {
            if (!visible(signature, 30) || signature.contains("【") || signature.contains("】")) {
                throw invalid("请填写 1 至 30 个字符的短信签名，去掉签名外的方头括号");
            }
            switch (provider) {
                case "ALIYUN" -> {
                    if (!templateId.matches("SMS_[0-9]{1,32}") || !appId.isEmpty()) {
                        throw invalid("阿里云模板编号应为 SMS_ 加数字，应用编号请留空");
                    }
                }
                case "TENCENT" -> {
                    if (!templateId.matches("[1-9][0-9]{0,31}") || !appId.matches("[1-9][0-9]{0,31}")) {
                        throw invalid("腾讯云模板编号和应用编号均须为正整数");
                    }
                }
                default -> throw invalid("请选择支持的短信厂商");
            }
            references("KB_SMS_", accessKeyRef, secretRef);
        }

        @Override
        public String toString() {
            return "Sms[已隐藏]";
        }
    }

    record Mail(String id, String name, String host, int port, String tls, String from, String sender,
            String usernameRef, String passwordRef, boolean enabled, boolean primary) implements Channel<Mail> {
        @Override
        public Mail flags(boolean active, boolean preferred) {
            return new Mail(id, name, host, port, tls, from, sender, usernameRef, passwordRef, active, preferred);
        }

        @Override
        public void check() {
            if (!domain(host) || port < 1 || port > 65535) {
                throw invalid("请填写 SMTP 服务器域名和 1 至 65535 范围内的端口");
            }
            if (!("SSL".equals(tls) || "STARTTLS".equals(tls))) {
                throw invalid("请选择 TLS 直连或强制 STARTTLS");
            }
            if (port == 465 && !"SSL".equals(tls) || port == 587 && !"STARTTLS".equals(tls)) {
                throw invalid("465 端口使用 TLS 直连，587 端口使用强制 STARTTLS");
            }
            int split = from.indexOf('@');
            if (split <= 0 || from.length() > 254 || !ADDRESS_USER.matcher(from.substring(0, split)).matches()
                    || from.startsWith(".") || from.charAt(split - 1) == '.' || from.contains("..")
                    || !domain(from.substring(split + 1))) {
                throw invalid("请填写完整的发件邮箱地址");
            }
            if (!visible(sender, 48) || sender.codePoints().anyMatch(c -> "<>@,;:\\\"".indexOf(c) >= 0)) {
                throw invalid("请填写 1 至 48 个字符的发件人名称，不要包含地址、引号或分隔符");
            }
            references("KB_MAIL_", usernameRef, passwordRef);
        }

        @Override
        public String toString() {
            return "Mail[已隐藏]";
        }
    }

    private static boolean visible(String text, int limit) {
        return ProtocolJson.textWithin(text, 1, limit) && text.equals(ProtocolJson.trimQuestion(text))
                && text.codePoints().noneMatch(c -> Character.isISOControl(c) || Character.getType(c) == Character.FORMAT
                        || c == 0x2028 || c == 0x2029);
    }

    private static boolean domain(String value) {
        if (value.length() > 253) {
            return false;
        }
        String[] labels = value.split("\\.", -1);
        if (labels.length < 2 || !labels[labels.length - 1].matches("[a-zA-Z]{2,63}")) {
            return false;
        }
        for (String label : labels) {
            if (!DOMAIN_LABEL.matcher(label).matches()) {
                return false;
            }
        }
        return true;
    }

    private static void references(String prefix, String first, String second) {
        for (String value : List.of(first, second)) {
            if (value.length() > 64 || !value.startsWith(prefix)
                    || !REF.matcher(value.substring(prefix.length())).matches()) {
                throw invalid("请填写以 " + prefix + " 开头的环境变量名，后缀以大写字母开头，不要填写真实凭据");
            }
        }
        if (first.equals(second)) {
            throw invalid("两个凭据引用不能相同");
        }
    }

    static void validate(State state) {
        validateRows(state.sms());
        validateRows(state.mail());
    }

    /** 载入快照时重验唯一约束。启用列表恰有一项默认，全停用时无默认项。 */
    private static void validateRows(List<? extends Channel<?>> rows) {
        if (rows.size() > LIMIT) {
            throw conflict("短信、邮件各最多保存 32 条配置");
        }
        var ids = new HashSet<String>();
        var names = new HashSet<String>();
        int defaults = 0;
        boolean active = false;
        for (Channel<?> row : rows) {
            try {
                if (!ProtocolJson.uuid(row.id()).toString().equals(row.id()) || !ids.add(row.id())) {
                    throw invalid("配置标识重复或无效");
                }
            } catch (IllegalArgumentException badId) {
                throw invalid("配置标识无效");
            }
            if (!visible(row.name(), 48)) {
                throw invalid("配置名称应为 1 至 48 个可见字符，首尾不能有空格");
            }
            if (!names.add(Normalizer.normalize(row.name(), Normalizer.Form.NFKC).toLowerCase(Locale.ROOT))) {
                throw conflict("同类配置名称已存在");
            }
            row.check();
            active |= row.enabled();
            if (row.primary()) {
                if (!row.enabled()) {
                    throw invalid("默认配置必须启用");
                }
                defaults++;
            }
        }
        if (defaults != (active ? 1 : 0)) {
            throw invalid("有启用项时须指定唯一的默认配置");
        }
    }

    static State change(State state, String method, String section, String id, JsonNode input) {
        State next = switch (section) {
            case "sms" -> new State(edit(state.sms(), Sms.class, method, id, input), state.mail());
            case "mail" -> new State(state.sms(), edit(state.mail(), Mail.class, method, id, input));
            default -> throw missing();
        };
        validate(next);
        return next;
    }

    /** 只在当前类别内确定目标。状态改变和默认项切换作为同一份候选快照提交。 */
    private static <T extends Channel<T>> List<T> edit(List<T> current, Class<T> type,
            String method, String id, JsonNode input) {
        var rows = new ArrayList<>(current);
        boolean create = method.equals("POST") && id == null;
        T before = create ? null : rows.stream().filter(item -> item.id().equals(id))
                .findFirst().orElseThrow(SystemFailure::missing);
        if (method.equals("DELETE") && input == null) {
            rows.remove(before);
        } else {
            if (!create && !method.equals("PUT")) {
                throw missing();
            }
            if (!(input instanceof ObjectNode body) || body.has("id")) {
                throw invalid("请填写完整配置，标识由系统生成");
            }
            T after;
            if (!create && body.size() == 1 && body.has("action")) {
                after = switch (body.path("action").asText()) {
                    case "enable" -> before.flags(true, before.primary());
                    case "disable" -> before.flags(false, false);
                    case "default" -> before.flags(before.enabled(), true);
                    default -> throw invalid("配置操作无效");
                };
            } else {
                String key = create ? UUID.randomUUID().toString() : id;
                after = SystemService.parse(body.deepCopy().put("id", key), type);
            }
            if (after.primary()) {
                if (!after.enabled()) {
                    throw invalid("请先启用配置，再设为默认");
                }
                rows.replaceAll(row -> row.primary() ? row.flags(true, false) : row);
            }
            if (create) {
                rows.add(after);
            } else {
                rows.set(current.indexOf(before), after);
            }
        }
        // 首次启用、默认项被停用或移除时，按稳定的创建顺序选取第一项。
        if (rows.stream().noneMatch(Channel::primary)) {
            for (int i = 0; i < rows.size(); i++) {
                if (rows.get(i).enabled()) {
                    rows.set(i, rows.get(i).flags(true, true));
                    break;
                }
            }
        }
        return rows;
    }
}
