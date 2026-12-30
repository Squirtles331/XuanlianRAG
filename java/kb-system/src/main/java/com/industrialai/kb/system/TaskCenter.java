package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.time.DateTimeException;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;
import org.springframework.scheduling.support.CronExpression;

/**
 * 管理台本机巡检任务。调用方在同一持久化锁内完成鉴权、读取、状态转换与原子提交。
 * 处理器只计算当前快照的统计结果，进程中断重算也不会重复写文件、发消息或访问外部服务。
 */
final class TaskCenter {

    private static final int JOB_LIMIT = 32;
    private static final int LOG_LIMIT = 200;
    private static final int MANUAL_DELAY = 8;
    private static final int EXPIRY_SECONDS = 300;
    private static final Set<String> HANDLERS = Set.of("inventory", "storage", "audit");
    private static final Set<String> TRIGGERS = Set.of("MANUAL", "RETRY", "SCHEDULED");
    private static final Set<String> STATUSES = Set.of("PENDING", "SUCCESS", "STOPPED", "FAILED");

    private TaskCenter() {
    }

    record State(List<Job> jobs, List<Log> logs) {
        State {
            jobs = List.copyOf(jobs);
            logs = List.copyOf(logs);
        }

        static State empty() {
            return new State(List.of(), List.of());
        }
    }

    record Job(String id, String name, String handler, String schedule, String expression, boolean enabled,
            String nextRunAt) {

        Job scheduled(boolean active, String next) {
            return new Job(id, name, handler, schedule, expression, active, next);
        }
    }

    record Log(String id, String taskId, String name, String handler, String trigger, String status,
            String queuedAt, String runAt, String finishedAt, String retryOf, String summary) {

        boolean pending() {
            return status.equals("PENDING");
        }

        Log finish(Instant now, String outcome, String result) {
            return new Log(id, taskId, name, handler, trigger, outcome, queuedAt, runAt, now.toString(), retryOf, result);
        }
    }

    private record Form(String name, String handler, String schedule, String expression, boolean enabled) {
    }

    private record Operation(String action) {
    }

    private record BatchOperation(String action, String logId) {
    }

    /** 启动恢复与写入均核对任务、批次和回执对应关系，避免损坏的排队记录在重启后执行。 */
    static void validate(State data) {
        if (data.jobs().size() > JOB_LIMIT || data.logs().size() > LOG_LIMIT) {
            throw invalid("最多保存 32 项任务和 200 条批次记录");
        }
        Map<String, Job> jobs = new HashMap<>();
        for (Job job : data.jobs()) {
            uuid(job.id());
            validateLabel(job.name(), job.handler());
            if (jobs.put(job.id(), job) != null) {
                throw invalid("任务标识重复");
            }
            CronExpression cron = schedule(job.schedule(), job.expression());
            if (job.enabled()) {
                Instant next = time(job.nextRunAt());
                if (cron != null && !next.equals(after(cron, next.minusNanos(1)))) {
                    throw invalid("下次执行时间与表达式不符");
                }
            } else if (!job.nextRunAt().isEmpty()) {
                throw invalid("停用任务不能保留计划时间");
            }
        }

        Set<String> queued = new HashSet<>();
        Set<String> retried = new HashSet<>();
        Map<String, Log> logs = new HashMap<>();
        for (Log log : data.logs()) {
            uuid(log.id());
            uuid(log.taskId());
            validateLabel(log.name(), log.handler());
            if (logs.put(log.id(), log) != null || !TRIGGERS.contains(log.trigger())
                    || !STATUSES.contains(log.status()) || !ProtocolJson.textWithin(log.summary(), 1, 200)
                    || log.summary().codePoints().anyMatch(Character::isISOControl)) {
                throw invalid("任务日志格式错误");
            }
            Instant queuedAt = time(log.queuedAt());
            Instant runAt = time(log.runAt());
            if (!runAt.equals(queuedAt.plusSeconds(delay(log.trigger())))) {
                throw invalid("批次排队时间无效");
            }
            if (log.pending()) {
                Job job = jobs.get(log.taskId());
                if (job == null || !job.enabled() || !job.handler().equals(log.handler())
                        || !job.name().equals(log.name()) || !queued.add(job.id()) || !log.finishedAt().isEmpty()) {
                    throw invalid("待执行批次与任务不符");
                }
            } else {
                Instant finished = time(log.finishedAt());
                if (!log.status().equals("STOPPED") && finished.isBefore(runAt)) {
                    throw invalid("批次完成时间无效");
                }
            }
            if (log.trigger().equals("RETRY")) {
                uuid(log.retryOf());
                // 历史按新到旧排列。若原批次仍在窗口内，它必须比重试批次更早入队。
                if (logs.containsKey(log.retryOf()) || !retried.add(log.retryOf())) {
                    throw invalid("无效或重复的重试批次");
                }
            } else if (!log.retryOf().isEmpty()) {
                throw invalid("普通批次不能关联重试来源");
            }
        }
        for (Log log : data.logs()) {
            Log original = logs.get(log.retryOf());
            if (original != null && !retryable(original, log.taskId(), log.handler())) {
                throw invalid("重试批次与原批次不符");
            }
        }
    }

    static State change(SystemState state, String method, String id, JsonNode input, Instant now) {
        State data = state.tasks();
        var jobs = new ArrayList<>(data.jobs());
        var logs = new ArrayList<>(data.logs());
        if ("POST".equals(method) && id == null) {
            jobs.add(0, job(UUID.randomUUID().toString(), input, now));
        } else {
            Job job = jobs.stream().filter(item -> item.id().equals(id)).findFirst().orElseThrow(SystemFailure::missing);
            if ("DELETE".equals(method) && input == null) {
                cancel(logs, id, now, "任务已删除");
                jobs.remove(job);
            } else if ("PUT".equals(method) && input != null && input.isObject()) {
                command(jobs, logs, job, input, now);
            } else {
                throw missing();
            }
        }
        State next = new State(jobs, logs);
        validate(next);
        return next;
    }

    private static Job job(String id, JsonNode input, Instant now) {
        if (input == null || !input.isObject()) {
            throw invalid("请填写任务配置");
        }
        Form form = SystemService.parse(input, Form.class);
        validateLabel(form.name(), form.handler());
        var job = new Job(id, form.name(), form.handler(), form.schedule(), form.expression(), form.enabled(), "");
        String next = nextRun(job, now);
        return job.enabled() ? job.scheduled(true, next) : job;
    }

    private static void command(List<Job> jobs, List<Log> logs, Job job, JsonNode input, Instant now) {
        String action = input.path("action").textValue();
        int index = jobs.indexOf(job);
        if ("edit".equals(action)) {
            requireIdle(job, logs);
            ObjectNode form = ((ObjectNode) input).deepCopy();
            form.remove("action");
            jobs.set(index, job(job.id(), form, now));
        } else if ("stop".equals(action) || "retry".equals(action)) {
            BatchOperation request = SystemService.parse(input, BatchOperation.class);
            Log batch = logs.stream().filter(log -> log.taskId().equals(job.id()) && log.id().equals(request.logId()))
                    .findFirst().orElseThrow(SystemFailure::missing);
            if ("stop".equals(action)) {
                if (!batch.pending()) {
                    throw conflict("该批次已结束，无法停止");
                }
                logs.set(logs.indexOf(batch), batch.finish(now, "STOPPED", "管理员停止了待执行批次"));
            } else {
                if (!retryable(batch, job.id(), job.handler())
                        || logs.stream().anyMatch(log -> log.retryOf().equals(batch.id()))) {
                    throw conflict("仅可重试处理器未改变且尚未重试的失败或停止批次");
                }
                enqueue(logs, job, "RETRY", batch.id(), now);
            }
        } else {
            Operation operation = SystemService.parse(input, Operation.class);
            switch (operation.action()) {
                case "run" -> enqueue(logs, job, "MANUAL", "", now);
                case "enable" -> {
                    if (job.enabled()) {
                        throw conflict("任务已启用");
                    }
                    jobs.set(index, job.scheduled(true, nextRun(job, now)));
                }
                case "disable" -> {
                    if (!job.enabled()) {
                        throw conflict("任务已停用");
                    }
                    cancel(logs, job.id(), now, "任务已停用");
                    jobs.set(index, job.scheduled(false, ""));
                }
                default -> throw invalid("未知任务操作");
            }
        }
    }

    private static boolean retryable(Log original, String taskId, String handler) {
        return original.taskId().equals(taskId) && original.handler().equals(handler)
                && (original.status().equals("FAILED") || original.status().equals("STOPPED"));
    }

    private static void cancel(List<Log> logs, String taskId, Instant now, String summary) {
        logs.replaceAll(log -> log.pending() && log.taskId().equals(taskId)
                ? log.finish(now, "STOPPED", summary) : log);
    }

    private static void requireIdle(Job job, List<Log> logs) {
        if (logs.stream().anyMatch(log -> log.pending() && log.taskId().equals(job.id()))) {
            throw conflict("该任务已有待执行批次，请等待或先停止该批次");
        }
    }

    private static int delay(String trigger) {
        return trigger.equals("SCHEDULED") ? 1 : MANUAL_DELAY;
    }

    private static void enqueue(List<Log> logs, Job job, String trigger, String retryOf, Instant now) {
        if (!job.enabled()) {
            throw conflict("请先启用任务");
        }
        requireIdle(job, logs);
        logs.add(0, new Log(UUID.randomUUID().toString(), job.id(), job.name(), job.handler(), trigger, "PENDING",
                now.toString(), now.plusSeconds(delay(trigger)).toString(), "", retryOf, "等待本机巡检"));
        // 待执行项也是恢复依据。只从最老的已结束批次开始淘汰。
        if (logs.size() > LOG_LIMIT) {
            int oldest = logs.size() - 1;
            while (logs.get(oldest).pending()) {
                oldest--;
            }
            logs.remove(oldest);
        }
    }

    /**
     * 恢复时每个任务最多补一批，重叠时保留已排队批次。超期五分钟的批次停止，须由管理员显式重试。
     * 下一次执行时间、批次和结果同一快照提交，因此重复推进同一时刻不会再创建或消费批次。
     */
    static State tick(SystemState state, Instant now) {
        State data = state.tasks();
        if (data.jobs().isEmpty()) {
            return data;
        }
        List<Job> jobs = new ArrayList<>(data.jobs());
        List<Log> logs = new ArrayList<>(data.logs());
        Set<String> pending = new HashSet<>();
        for (int i = 0; i < logs.size(); i++) {
            Log log = logs.get(i);
            if (log.pending()) {
                Instant runAt = Instant.parse(log.runAt());
                if (now.isBefore(runAt)) {
                    pending.add(log.taskId());
                } else {
                    Log outcome = now.isAfter(runAt.plusSeconds(EXPIRY_SECONDS))
                            ? log.finish(now, "STOPPED", "批次逾期超过五分钟，已停止") : execute(state, log, now);
                    logs.set(i, outcome);
                }
            }
        }
        for (int i = 0; i < jobs.size(); i++) {
            Job job = jobs.get(i);
            if (job.enabled() && !now.isBefore(Instant.parse(job.nextRunAt()))) {
                if (!pending.contains(job.id())) {
                    enqueue(logs, job, "SCHEDULED", "", now);
                }
                jobs.set(i, job.scheduled(true, nextRun(job, now)));
            }
        }
        if (jobs.equals(data.jobs()) && logs.equals(data.logs())) {
            return data;
        }
        return new State(jobs, logs);
    }

    /** 所有巡检只输出聚合数字，不将账号、文件名、文件内容、异常消息等带入日志。 */
    private static Log execute(SystemState state, Log log, Instant now) {
        try {
            return switch (log.handler()) {
                case "inventory" -> log.finish(now, "SUCCESS", "用户 " + state.users().size() + "，部门 "
                        + state.departments().size() + "，角色 " + state.roles().size() + "，字典 "
                        + state.dictionaries().size() + "，公告 " + state.notices().notices().size());
                case "storage" -> storage(state, log, now);
                case "audit" -> {
                    SystemPolicy policy = new SystemPolicy(state, state.owner());
                    long active = state.users().stream().filter(user -> policy.accessible(user.id())).count();
                    yield log.finish(now, "SUCCESS", "管理数据关联校验通过，可访问用户 " + active
                            + "，不可访问用户 " + (state.users().size() - active));
                }
                default -> throw invalid("处理器不在内置列表中");
            };
        } catch (RuntimeException failed) {
            return log.finish(now, "FAILED", "巡检失败，请检查当前管理数据和配置");
        }
    }

    private static Log storage(SystemState state, Log log, Instant now) {
        Map<String, Integer> usage = new HashMap<>();
        int total = 0;
        int trash = 0;
        int oversized = 0;
        for (FileCenter.Node file : state.files().items()) {
            if (!file.folder()) {
                int size = file.bytes();
                total += size;
                usage.merge(file.owner(), size, Integer::sum);
                if (!file.active()) {
                    trash += size;
                }
                if (size > state.storage().maxFileKiB() * 1024) {
                    oversized++;
                }
            }
        }
        long excess = usage.values().stream().filter(size -> size > state.storage().quotaKiB() * 1024).count();
        String result = "已用 " + total + " 字节，回收站 " + trash + " 字节，超出单文件上限 "
                + oversized + " 项，超配额用户 " + excess + " 人";
        return log.finish(now, excess + oversized == 0 ? "SUCCESS" : "FAILED", result);
    }

    private static void uuid(String id) {
        try {
            if (!ProtocolJson.uuid(id).toString().equals(id)) {
                throw new IllegalArgumentException();
            }
        } catch (IllegalArgumentException malformed) {
            throw invalid("任务或批次标识无效");
        }
    }

    private static void validateLabel(String name, String handler) {
        if (!HANDLERS.contains(handler) || !ProtocolJson.textWithin(name, 1, 48)
                || !name.equals(ProtocolJson.trimQuestion(name))
                || name.codePoints().anyMatch(c -> Character.isISOControl(c) || Character.getType(c) == Character.FORMAT)) {
            throw invalid("请选择内置处理器并填写 1 至 48 字的任务名称");
        }
    }

    private static Instant time(String text) {
        try {
            Instant value = Instant.parse(text);
            if (!value.toString().equals(text)) {
                throw invalid("时间须为规范 UTC 时间");
            }
            return value;
        } catch (DateTimeException badTime) {
            throw invalid("任务时间无效");
        }
    }

    private static CronExpression schedule(String mode, String value) {
        if (mode.equals("fixed") && value.matches("[1-9][0-9]{1,4}") && Integer.parseInt(value) <= 86400) {
            return null;
        }
        if (mode.equals("cron") && value.length() <= 100 && value.matches("[a-zA-Z0-9*,?/# -]+")
                && value.split(" ", -1).length == 6 && !value.matches(".*[0-9]{6}.*")) {
            try {
                return CronExpression.parse(value);
            } catch (IllegalArgumentException malformed) {
                throw invalid("Cron 表达式无效，请检查六个时间字段");
            }
        }
        throw invalid("固定频率为 10 至 86400 秒，Cron 使用六段 UTC 表达式");
    }

    private static String nextRun(Job job, Instant now) {
        CronExpression cron = schedule(job.schedule(), job.expression());
        if (cron != null) {
            return after(cron, now).toString();
        }
        int interval = Integer.parseInt(job.expression());
        if (job.nextRunAt().isEmpty()) {
            return now.plusSeconds(interval).toString();
        }
        // 固定频率从原计划时刻算起，按整周期跳过错过的时段，不随轮询和排队延迟漂移。
        Instant due = Instant.parse(job.nextRunAt());
        long periods = Duration.between(due, now).getSeconds() / interval + 1;
        return due.plusSeconds(periods * interval).toString();
    }

    private static Instant after(CronExpression cron, Instant now) {
        try {
            ZonedDateTime next = cron.next(now.atZone(ZoneOffset.UTC));
            if (next != null) {
                return next.toInstant();
            }
        } catch (DateTimeException | ArithmeticException malformed) {
            throw invalid("Cron 表达式的时间范围无效");
        }
        throw invalid("Cron 表达式没有可执行的日期");
    }
}
