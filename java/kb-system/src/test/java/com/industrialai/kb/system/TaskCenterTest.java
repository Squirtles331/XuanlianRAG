package com.industrialai.kb.system;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.util.Base64;
import java.util.Arrays;
import java.util.EnumSet;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.TaskCenter.Job;
import com.industrialai.kb.system.TaskCenter.Log;
import com.industrialai.kb.system.TaskCenter.State;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/**
 * 用明确的 UTC 时刻推进真实调度逻辑，避免测试依赖墙钟等待。
 * 并发与恢复用例在独占的本机私有目录中经过同一管理服务和持久化入口。
 */
class TaskCenterTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final UUID ADMIN = UUID.randomUUID();
    private static final Instant START = Instant.parse("2026-01-01T00:00:00Z");
    private SystemState state = SystemState.initial(ADMIN.toString());

    @Test
    void fixedRateKeepsItsOriginalPhaseAndCoalescesMissedIntervals() {
        assertThat(TaskCenter.tick(state, START)).isSameAs(state.tasks());
        Job job = add(form().put("expression", "10"));
        assertThat(job.nextRunAt()).isEqualTo(START.plusSeconds(10).toString());
        assertThat(TaskCenter.tick(state, START.plusSeconds(10).minusNanos(1))).isSameAs(state.tasks());
        tick(49);
        assertThat(state.tasks().jobs().get(0).nextRunAt()).isEqualTo(START.plusSeconds(50).toString());
        assertThat(state.tasks().logs()).hasSize(1);
        assertThat(latest().status()).isEqualTo("PENDING");
        assertThat(latest().trigger()).isEqualTo("SCHEDULED");
        assertThat(TaskCenter.tick(state, START.plusSeconds(49))).isSameAs(state.tasks());
        tick(50);
        assertThat(state.tasks().logs()).extracting(Log::status).containsExactly("PENDING", "SUCCESS");
        tick(51);
        assertThat(latest().summary()).contains("用户 0", "字典 0");
        assertThat(TaskCenter.tick(state, START)).isSameAs(state.tasks());
    }

    @Test
    void cronUsesUtcSixFieldsIncludingBusinessDaysAndLeapYears() {
        Job workday = add(cron("0 30 8 * * MON-FRI").put("handler", "audit"));
        assertThat(workday.nextRunAt()).isEqualTo("2026-01-01T08:30:00Z");
        Job leap = add(cron("0 0 0 29 FEB *"));
        assertThat(leap.nextRunAt()).isEqualTo("2028-02-29T00:00:00Z");
        long friday = 86400 + 8 * 3600 + 1800;
        tick(friday);
        assertThat(state.tasks().jobs().get(1).nextRunAt()).isEqualTo("2026-01-05T08:30:00Z");
        tick(friday + 1);
        assertThat(latest().summary()).contains("关联校验通过");
        assertThat(latest().status()).isEqualTo("SUCCESS");
    }

    @ParameterizedTest
    @ValueSource(strings = {"0 0 * * *", "@daily", "0 0 0 30 FEB *", "60 * * * * *", "*/0 * * * * *",
            "0 0 0 * * * *", "0 0 0 * * MON\n", "0 0 0 ? 13 MON", "0 0 0 * * MON#123456"})
    void rejectsInvalidCronEvenForDisabledTargets(String expression) {
        reject(422, () -> add(cron(expression).put("enabled", false)));
        assertThat(state.tasks()).isEqualTo(State.empty());
    }

    @Test
    void acceptsOnlyBoundedSchedulesKnownHandlersAndStrictTypes() {
        for (String seconds : List.of("0", "9", "-5", "010", "86401", "1000000", "1.5")) {
            reject(422, () -> add(form().put("expression", seconds)));
        }
        reject(422, () -> add(form().put("name", "标题\n换行")));
        reject(422, () -> add(form().put("name", "长".repeat(49))));
        reject(422, () -> add(form().put("handler", "unknown")));
        reject(422, () -> add(form().put("expression", 60)));
        reject(422, () -> add(form().put("enabled", "true")));
        reject(422, () -> add(form().put("script", "not-supported")));
        Job job = add(form().put("expression", "86400"));
        assertThat(job.nextRunAt()).isEqualTo("2026-01-02T00:00:00Z");
        reject(422, () -> update(job, operation("run").put("handler", "storage"), 1));
        reject(422, () -> update(job, operation("unknown"), 1));
        reject(422, () -> update(job, operation("stop"), 1));
        reject(404, () -> change("DELETE", UUID.randomUUID().toString(), null, 1));
    }

    @Test
    void lifecycleAndManualRequestsDoNotCreateOverlappingBatches() {
        Job job = add(form().put("enabled", false));
        assertThat(job.nextRunAt()).isEmpty();
        reject(409, () -> update(job, operation("run"), 0));
        update(job, operation("enable"), 0);
        reject(409, () -> update(job, operation("enable"), 0));
        update(job, form().put("action", "edit").put("name", "新任务").put("expression", "10"), 1);
        update(job, operation("run"), 5);
        assertThat(latest().name()).isEqualTo("新任务");
        assertThat(latest().runAt()).isEqualTo(START.plusSeconds(13).toString());
        reject(409, () -> update(job, operation("run"), 6));
        reject(409, () -> update(job, form().put("action", "edit"), 6));
        tick(11);
        assertThat(state.tasks().logs()).hasSize(1);
        assertThat(latest().trigger()).isEqualTo("MANUAL");
        tick(13);
        assertThat(latest().status()).isEqualTo("SUCCESS");
        update(job, operation("run"), 14);
        update(job, operation("disable"), 15);
        assertThat(latest().status()).isEqualTo("STOPPED");
        assertThat(TaskCenter.tick(state, START.plusSeconds(100))).isSameAs(state.tasks());
        update(job, operation("enable"), 101);
        update(job, operation("run"), 102);
        change("DELETE", job.id(), null, 103);
        assertThat(state.tasks().jobs()).isEmpty();
        assertThat(state.tasks().logs()).extracting(Log::status).containsExactly("STOPPED", "STOPPED", "SUCCESS");
    }

    @Test
    void stopAndRetryOnlyAffectTheSpecifiedTaskAndBatch() {
        Job job = add(form());
        Job other = add(form().put("name", "另一个任务"));
        update(job, operation("run"), 1);
        Log original = latest();
        ObjectNode stop = operation("stop").put("logId", original.id());
        ObjectNode retry = operation("retry").put("logId", original.id());
        reject(404, () -> update(other, stop, 2));
        reject(409, () -> update(job, retry, 2));
        update(job, stop, 2);
        reject(409, () -> update(job, stop, 3));
        update(job, retry, 3);
        assertThat(latest().trigger()).isEqualTo("RETRY");
        assertThat(latest().retryOf()).isEqualTo(original.id());
        tick(11);
        assertThat(latest().status()).isEqualTo("SUCCESS");
        reject(409, () -> update(job, retry, 12));
        reject(409, () -> update(job, operation("retry").put("logId", latest().id()), 12));
        assertThat(state.tasks().logs()).hasSize(2);
    }

    @Test
    void detectsStorageViolationAndRetriesAgainstCorrectedLimitsWithoutLoggingContent() {
        String fileName = "synthetic-only.txt";
        String content = Base64.getEncoder().encodeToString(new byte[2048]);
        var upload = JSON.createObjectNode().put("name", fileName).put("folder", false)
                .put("parentId", "").put("content", content);
        var files = FileCenter.change(state.files(), state, state.owner(), "POST", null, upload, START);
        files = FileCenter.change(files, state, state.owner(), "DELETE", files.items().get(0).id(), null, START);
        ObjectNode data = JSON.valueToTree(state);
        data.set("files", JSON.valueToTree(files));
        data.set("storage", JSON.valueToTree(new SystemState.Storage(true, 1, 1)));
        state = SystemService.parse(data, SystemState.class);
        Job job = add(form().put("handler", "storage"));
        update(job, operation("run"), 0);
        tick(8);
        assertThat(latest().status()).isEqualTo("FAILED");
        assertThat(latest().summary()).contains("回收站 2048", "超配额用户 1")
                .doesNotContain(fileName, content, state.owner());
        data = JSON.valueToTree(state);
        data.set("storage", JSON.valueToTree(SystemState.DEFAULT_STORAGE));
        state = SystemService.parse(data, SystemState.class);
        update(job, operation("retry").put("logId", latest().id()), 9);
        tick(17);
        assertThat(latest().status()).isEqualTo("SUCCESS");
        assertThat(state.files()).isEqualTo(files);
    }

    @Test
    void expiredPendingWorkStopsAndCannotBeRetriedWithDifferentHandler() {
        Job job = add(form().put("expression", "86400"));
        update(job, operation("run"), 0);
        tick(309);
        assertThat(latest().status()).isEqualTo("STOPPED");
        assertThat(latest().summary()).contains("逾期");
        update(job, form().put("action", "edit").put("handler", "storage"), 310);
        reject(409, () -> update(job, operation("retry").put("logId", latest().id()), 311));
    }

    @Test
    void logRetentionIsBoundedAndPreservesQueuedWork() {
        for (int i = 1; i <= 32; i++) {
            add(form().put("name", "任务" + i));
        }
        reject(422, () -> add(form()));
        tick(60);
        tick(61);
        tick(120);
        tick(121);
        tick(180);
        tick(181);
        tick(240);
        tick(241);
        tick(300);
        tick(301);
        tick(360);
        tick(361);
        tick(420);
        assertThat(state.tasks().logs()).hasSize(200);
        assertThat(state.tasks().logs().stream().filter(Log::pending)).hasSize(32);
        tick(421);
        assertThat(state.tasks().logs()).allMatch(log -> log.status().equals("SUCCESS"));
    }

    @Test
    void damagedPendingAndHistoricalRecordsCannotBeRecovered() {
        Job job = add(form());
        update(job, operation("run"), 0);
        var pending = latest();
        reject(422, () -> TaskCenter.validate(new State(List.of(), List.of(pending))));
        reject(422, () -> TaskCenter.validate(new State(List.of(job), List.of(pending, pending))));
        reject(422, () -> TaskCenter.validate(new State(List.of(job, job), List.of())));
        reject(422, () -> TaskCenter.validate(new State(List.of(job.scheduled(true, "bad-date")), List.of())));
        reject(422, () -> TaskCenter.validate(new State(List.of(job.scheduled(false, job.nextRunAt())), List.of())));
        reject(422, () -> TaskCenter.validate(new State(List.of(job),
                List.of(pending.finish(START, "SUCCESS", "不应提前完成")))));
    }

    @Test
    void realCommitSerializesConcurrentRequestsAndRestartsConsumeOnce(@TempDir Path temporary) throws Exception {
        Path directory = Files.createDirectory(temporary.resolve("tasks"));
        var acl = Files.getFileAttributeView(directory, AclFileAttributeView.class);
        acl.setAcl(List.of(AclEntry.newBuilder().setPrincipal(acl.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class)).setFlags(FILE_INHERIT, DIRECTORY_INHERIT)
                .build()));
        Path registry = Files.writeString(directory.resolve("registry.json"), "fixture");
        UUID other = UUID.randomUUID();
        try (var store = new LocalSystemStore(directory, registry)) {
            var service = new SystemService(store, ADMIN);
            var account = JSON.createObjectNode().put("id", other.toString()).put("name", "虚构用户")
                    .put("departmentId", "").put("enabled", true);
            account.putArray("roleIds");
            service.change(ADMIN, 1, "POST", "users", null, account);
            assertThat(service.read(other).tasks()).isNull();
            reject(403, () -> service.change(other, 2, "POST", "tasks", null, form()));
            var created = service.change(ADMIN, 2, "POST", "tasks", null, form().put("expression", "86400"));
            String id = created.tasks().jobs().get(0).id();
            var ready = new CountDownLatch(1);
            var pool = Executors.newFixedThreadPool(2);
            try {
                var first = pool.submit(() -> runOnce(service, id, ready));
                var second = pool.submit(() -> runOnce(service, id, ready));
                ready.countDown();
                assertThat(List.of(first.get(10, TimeUnit.SECONDS), second.get(10, TimeUnit.SECONDS)))
                        .containsExactlyInAnyOrder(200, 412);
            } finally {
                pool.shutdownNow();
            }
            assertThat(service.read(ADMIN).tasks().logs()).hasSize(1);
        }
        try (var store = new LocalSystemStore(directory, registry)) {
            var service = new SystemService(store, ADMIN);
            var pending = service.read(ADMIN).tasks().logs().get(0);
            assertThat(pending.status()).isEqualTo("PENDING");
            Instant due = Instant.parse(pending.runAt());
            service.tick(due);
            byte[] committed = store.read();
            service.tick(due);
            assertThat(Arrays.equals(store.read(), committed)).isTrue();
            var snapshot = service.read(ADMIN);
            assertThat(snapshot.revision()).isEqualTo(4);
            assertThat(snapshot.tasks().logs()).extracting(Log::status).containsExactly("SUCCESS");
            assertThat(service.read(other).tasks()).isNull();
        }
    }

    private static int runOnce(SystemService service, String id, CountDownLatch ready) throws InterruptedException {
        ready.await();
        try {
            service.change(ADMIN, 3, "PUT", "tasks", id, operation("run"));
            return 200;
        } catch (SystemFailure failure) {
            return failure.status;
        }
    }

    private static ObjectNode form() {
        return JSON.createObjectNode().put("name", "本机概况").put("handler", "inventory")
                .put("schedule", "fixed").put("expression", "60").put("enabled", true);
    }

    private static ObjectNode cron(String expression) {
        return form().put("schedule", "cron").put("expression", expression);
    }

    private static ObjectNode operation(String action) {
        return JSON.createObjectNode().put("action", action);
    }

    private Log latest() {
        return state.tasks().logs().get(0);
    }

    private Job add(ObjectNode body) {
        change("POST", null, body, 0);
        return state.tasks().jobs().get(0);
    }

    private void update(Job job, ObjectNode body, long offset) {
        change("PUT", job.id(), body, offset);
    }

    private void change(String method, String id, JsonNode input, long offset) {
        state = state.withTaskProgress(TaskCenter.change(state, method, id, input, START.plusSeconds(offset)));
    }

    private void tick(long seconds) {
        State progress = TaskCenter.tick(state, START.plusSeconds(seconds));
        TaskCenter.validate(progress);
        state = state.withTaskProgress(progress);
    }

    private static void reject(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }
}
