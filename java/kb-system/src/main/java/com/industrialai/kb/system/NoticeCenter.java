package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.time.DateTimeException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 公告、投递范围与个人回执共用管理台事务。到达发布时间即可读取，不启动调度进程。
 * 身份、用户和上级部门由管理服务按当前快照核验，这里每次按受众、发布时间和个人删除状态取交集。
 */
final class NoticeCenter {

    private static final int LIMIT = 128;
    private static final Comparator<Message> ORDER = Comparator.comparing(Message::pinned).reversed()
            .thenComparing(message -> Instant.parse(message.publishAt()), Comparator.reverseOrder())
            .thenComparing(Message::id);

    private NoticeCenter() {
    }

    record State(List<Notice> notices, List<Receipt> receipts) {
        State {
            notices = List.copyOf(notices);
            receipts = List.copyOf(receipts);
        }
    }

    /** 写入命令不接受主键或已读状态，避免客户端伪造他人回执。 */
    record Form(String title, String content, boolean allUsers, List<String> userIds,
            boolean published, String publishAt, boolean pinned, boolean popup) {
        Form {
            userIds = List.copyOf(userIds);
        }

        @Override
        public String toString() {
            return "公告表单";
        }
    }

    record Notice(String id, String title, String content, boolean allUsers, List<String> userIds,
            boolean published, String publishAt, boolean pinned, boolean popup) {
        Notice {
            userIds = List.copyOf(userIds);
        }

        boolean addresses(String subject) {
            return allUsers || userIds.contains(subject);
        }

        @Override
        public String toString() {
            return "系统公告";
        }
    }

    /** 没有回执代表未读。删除回执只对所属主体生效。 */
    record Receipt(String subject, String noticeId, boolean deleted) {
        @Override
        public String toString() {
            return "个人回执";
        }
    }

    /** 个人消息只带展示所需字段，不下发受众名单和其他人的阅读状态。 */
    record Message(String id, String title, String content, String publishAt, boolean pinned,
            boolean popup, boolean read) {
        @Override
        public String toString() {
            return "个人消息";
        }
    }

    record View(List<Notice> notices, List<Message> inbox, int unread) {
    }

    static State initial() {
        return new State(List.of(), List.of());
    }

    static void validate(State data, SystemState state) {
        if (data.notices().size() > LIMIT) {
            throw invalid("最多保留 128 条公告，请先清理旧公告");
        }
        Set<String> users = new HashSet<>();
        state.users().forEach(user -> users.add(user.id()));
        Map<String, Notice> notices = new HashMap<>();
        for (Notice notice : data.notices()) {
            try {
                if (!ProtocolJson.uuid(notice.id()).toString().equals(notice.id())) {
                    throw new IllegalArgumentException();
                }
            } catch (IllegalArgumentException badId) {
                throw invalid("公告标识无效");
            }
            if (notices.put(notice.id(), notice) != null) {
                throw conflict("公告标识重复");
            }
            validateText(notice.title(), 100, false);
            validateText(notice.content(), 4000, true);
            if (!notice.publishAt().isEmpty()) {
                parseTime(notice.publishAt());
            } else if (notice.published()) {
                throw invalid("已发布公告必须包含发布时间");
            }
            List<String> targets = notice.userIds();
            if ((notice.allUsers() && !targets.isEmpty())
                    || (!notice.allUsers() && targets.isEmpty() && notice.published())
                    || (targets.size() != new HashSet<>(targets).size())) {
                throw invalid("请选择全部用户或指定不重复的接收人");
            }
            if (!users.containsAll(targets)) {
                throw conflict("接收用户已不存在，请刷新后重选");
            }
        }
        users.add(state.owner());
        Map<String, Set<String>> processed = new HashMap<>();
        for (Receipt receipt : data.receipts()) {
            Notice notice = notices.get(receipt.noticeId());
            if (notice == null || !notice.published() || !users.contains(receipt.subject())
                    || !notice.addresses(receipt.subject())
                    || !processed.computeIfAbsent(receipt.subject(), ignored -> new HashSet<>()).add(receipt.noticeId())) {
                throw invalid("个人回执重复或与发布范围不符");
            }
        }
    }

    private static void validateText(String text, int max, boolean multiline) {
        if (!ProtocolJson.textWithin(text, 1, max) || !ProtocolJson.trimQuestion(text).equals(text)
                || text.codePoints().anyMatch(c -> (Character.isISOControl(c) && !(multiline && c == '\n'))
                        || Character.getType(c) == Character.FORMAT)) {
            throw invalid(multiline ? "正文须为 1 至 4000 字的纯文本" : "标题须为 1 至 100 字的单行文本");
        }
    }

    private static Instant parseTime(String value) {
        try {
            if (value.length() < 20 || value.length() > 30 || !value.endsWith("Z")) {
                throw invalid("发布时间须为带 Z 的 UTC 时间");
            }
            return OffsetDateTime.parse(value).toInstant();
        } catch (DateTimeException badTime) {
            throw invalid("发布时间无效");
        }
    }

    /** 删除个人回执和定向授权。最后一位接收人移除后保留草稿，不能自动扩大为全员公告。 */
    static State removeUser(State data, String subject) {
        List<Notice> notices = data.notices().stream().map(notice -> {
            if (!notice.userIds().contains(subject)) {
                return notice;
            }
            List<String> ids = notice.userIds().stream().filter(id -> !id.equals(subject)).toList();
            return new Notice(notice.id(), notice.title(), notice.content(), false, ids,
                    !ids.isEmpty() && notice.published(), notice.publishAt(), notice.pinned(), notice.popup());
        }).toList();
        return new State(notices, data.receipts().stream().filter(r -> !r.subject().equals(subject)).toList());
    }

    static View view(State data, String subject, boolean admin, Instant now) {
        Map<String, Receipt> receipts = new HashMap<>();
        data.receipts().stream().filter(r -> r.subject().equals(subject)).forEach(r -> receipts.put(r.noticeId(), r));
        List<Message> inbox = new ArrayList<>();
        int unread = 0;
        for (Notice notice : data.notices()) {
            if (!notice.published() || !notice.addresses(subject) || parseTime(notice.publishAt()).isAfter(now)) {
                continue;
            }
            Receipt receipt = receipts.get(notice.id());
            if (receipt != null && receipt.deleted()) {
                continue;
            }
            if (receipt == null) {
                unread++;
            }
            inbox.add(new Message(notice.id(), notice.title(), notice.content(), notice.publishAt(),
                    notice.pinned(), notice.popup(), receipt != null));
        }
        inbox.sort(ORDER);
        return new View(admin ? data.notices() : List.of(), List.copyOf(inbox), unread);
    }

    static State change(State data, SystemState state, String subject, boolean admin, String method,
            String section, String id, JsonNode input, Instant now) {
        if (admin != state.owner().equals(subject)) {
            throw SystemFailure.denied();
        }
        State next;
        if ("inbox".equals(section)) {
            next = recordReceipt(data, subject, method, id, input, now);
        } else if ("notices".equals(section)) {
            if (!admin) {
                throw SystemFailure.denied();
            }
            next = manage(data, method, id, input, now);
        } else {
            throw missing();
        }
        validate(next, state);
        return next;
    }

    private static State manage(State data, String method, String id, JsonNode input, Instant now) {
        List<Notice> notices = new ArrayList<>(data.notices());
        if ("POST".equals(method) && id == null) {
            notices.add(0, fromForm(UUID.randomUUID().toString(), input, now));
            return new State(notices, data.receipts());
        }
        Notice old = notices.stream().filter(n -> n.id().equals(id)).findFirst().orElseThrow(SystemFailure::missing);
        if ("DELETE".equals(method) && input == null) {
            notices.remove(old);
        } else if ("PUT".equals(method)) {
            Notice updated = fromForm(id, input, now);
            notices.set(notices.indexOf(old), updated);
            // 仅变更置顶、弹窗或接收名单时，仍在范围内的原回执有效。
            // 正文变更、撤回或重新排期后，旧阅读记录不能充当新版本的确认。
            if (updated.published() && old.title().equals(updated.title()) && old.content().equals(updated.content())
                    && old.publishAt().equals(updated.publishAt())) {
                return new State(notices, data.receipts().stream()
                        .filter(r -> !r.noticeId().equals(id) || updated.addresses(r.subject())).toList());
            }
        } else {
            throw missing();
        }
        return new State(notices, data.receipts().stream().filter(r -> !r.noticeId().equals(id)).toList());
    }

    private static Notice fromForm(String id, JsonNode input, Instant now) {
        if (input == null || !input.isObject()) {
            throw invalid("请填写公告内容");
        }
        Form form = SystemService.parse(input, Form.class);
        if (!form.allUsers() && form.userIds().isEmpty()) {
            throw invalid("请至少选择一名接收人");
        }
        String time = form.publishAt().isEmpty() ? (form.published() ? now.toString() : "")
                : parseTime(form.publishAt()).toString();
        return new Notice(id, form.title(), form.content(), form.allUsers(), form.userIds(),
                form.published(), time, form.pinned(), form.popup());
    }

    private static State recordReceipt(State data, String subject, String method, String id, JsonNode input, Instant now) {
        boolean delete = "DELETE".equals(method);
        boolean read = "PUT".equals(method) && input != null && input.isObject() && input.isEmpty();
        if (!read && !(delete && id != null && input == null)) {
            throw invalid("消息操作格式无效");
        }
        // 使用实时个人投影确定可写范围，避免猜测公告标识、全读预先消费未来消息或恢复已删除消息。
        List<Message> inbox = view(data, subject, false, now).inbox();
        if (id != null && inbox.stream().noneMatch(m -> m.id().equals(id))) {
            throw missing();
        }
        List<Receipt> receipts = new ArrayList<>(data.receipts());
        if (delete) {
            receipts.removeIf(r -> r.subject().equals(subject) && r.noticeId().equals(id));
            receipts.add(new Receipt(subject, id, true));
        } else {
            inbox.stream().filter(m -> !m.read() && (id == null || m.id().equals(id)))
                    .forEach(m -> receipts.add(new Receipt(subject, m.id(), false)));
        }
        return new State(data.notices(), receipts);
    }
}
