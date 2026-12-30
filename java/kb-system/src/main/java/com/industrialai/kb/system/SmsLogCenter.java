package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 当前空间的短信事件台账。只接收经过脱敏和归类的离线记录。
 * 记录由操作者导入，不代表本服务已发送短信或验证了服务商回执。
 */
final class SmsLogCenter {
    private static final int LIMIT = 500;
    private static final int BATCH = 100;
    private static final Pattern REFERENCE = Pattern.compile("SMS-[A-Z0-9]{8}");
    private static final Pattern MASK = Pattern.compile("[*]{7}[0-9]{4}");
    private static final Pattern TIME = Pattern.compile("20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z");
    private static final Set<String> ERRORS = Set.of("INVALID_NUMBER", "REJECTED", "RATE_LIMIT", "EXPIRED", "UNKNOWN");

    private SmsLogCenter() {
    }

    record State(List<Entry> rows) {
        State {
            rows = List.copyOf(rows);
        }

        static State empty() {
            return new State(List.of());
        }
    }

    record Entry(String id, String source, String provider, String reference, String recipient,
            String status, String reason, String eventAt) {
        @Override
        public String toString() {
            return "SmsLog[已隐藏]";
        }
    }

    /** 载入与提交共用校验。允许先导入回执再补发出记录，但同一引用只能有一次发出和一个最终结果。 */
    static void validate(State state) {
        if (state.rows().size() > LIMIT) {
            throw conflict("每个空间最多保留 500 条短信日志，请先导出并清理旧记录");
        }
        Set<String> ids = new HashSet<>();
        var sent = new HashMap<String, Entry>();
        var receipts = new HashMap<String, Entry>();
        for (Entry row : state.rows()) {
            if (!validId(row.id()) || !ids.add(row.id()) || !"IMPORT".equals(row.source())) {
                throw invalid("短信日志标识或来源无效");
            }
            if (!("ALIYUN".equals(row.provider()) || "TENCENT".equals(row.provider()))
                    || !REFERENCE.matcher(row.reference()).matches() || !MASK.matcher(row.recipient()).matches()) {
                throw invalid("请核对短信厂商、引用编号与脱敏号码格式");
            }
            boolean sending = "SENT".equals(row.status());
            boolean failed = "FAILED".equals(row.status());
            if (!(sending || failed || "DELIVERED".equals(row.status()))
                    || !(failed ? ERRORS.contains(row.reason()) : "NONE".equals(row.reason()))) {
                throw invalid("短信状态与失败类型不匹配");
            }
            if (!validTime(row.eventAt())) {
                throw invalid("请填写 2000 至 2099 年的有效 UTC 时间，精确到秒并以 Z 结尾");
            }
            String key = row.provider() + "/" + row.reference();
            if ((sending ? sent : receipts).putIfAbsent(key, row) != null) {
                throw conflict("同一厂商和引用编号只能有一条发送记录和一条最终回执");
            }
        }
        for (var item : receipts.entrySet()) {
            Entry submission = sent.get(item.getKey());
            Entry result = item.getValue();
            // 时间已规范化为定长 UTC 秒，按字符串排序即为事件先后顺序。
            if (submission != null && (!submission.recipient().equals(result.recipient())
                    || submission.eventAt().compareTo(result.eventAt()) > 0)) {
                throw conflict("同一引用的号码尾号需一致，且回执时间不能早于发送时间");
            }
        }
    }

    private static boolean validTime(String value) {
        try {
            return TIME.matcher(value).matches() && Instant.parse(value).toString().equals(value);
        } catch (DateTimeParseException invalidTime) {
            return false;
        }
    }

    private static boolean validId(String value) {
        try {
            return ProtocolJson.uuid(value).toString().equals(value);
        } catch (IllegalArgumentException invalidId) {
            return false;
        }
    }

    /** 材料、批次和目标都通过校验后才返回候选快照，重复和跨空间删除都不会产生部分变更。 */
    static State change(State state, String method, String id, JsonNode input) {
        if ("DELETE".equals(method) && id != null && input == null) {
            return remove(state, Set.of(id));
        }
        if (!"POST".equals(method) || id != null) {
            throw missing();
        }
        if (input == null || !input.isObject() || input.size() != 1) {
            throw invalid("请仅提交导入记录或待删除标识列表");
        }
        boolean deleting = input.has("deleteIds");
        JsonNode batch = input.path(deleting ? "deleteIds" : "rows");
        if (!batch.isArray() || batch.isEmpty() || batch.size() > BATCH) {
            throw invalid("每次须提交 1 至 100 条短信日志");
        }
        if (deleting) {
            var ids = new HashSet<String>();
            for (JsonNode item : batch) {
                if (!item.isTextual() || !validId(item.textValue()) || !ids.add(item.textValue())) {
                    throw invalid("请提交不重复的短信日志标识");
                }
            }
            return remove(state, ids);
        }
        var rows = new ArrayList<>(state.rows());
        for (JsonNode item : batch) {
            if (!(item instanceof ObjectNode row) || row.has("id") || row.has("source")) {
                throw invalid("短信日志标识和来源由系统生成");
            }
            var complete = row.deepCopy().put("id", UUID.randomUUID().toString()).put("source", "IMPORT");
            rows.add(SystemService.parse(complete, Entry.class));
        }
        var next = new State(rows);
        validate(next);
        return next;
    }

    private static State remove(State state, Set<String> ids) {
        var kept = state.rows().stream().filter(row -> !ids.contains(row.id())).toList();
        if (state.rows().size() - kept.size() != ids.size()) {
            throw missing();
        }
        return new State(kept);
    }
}
