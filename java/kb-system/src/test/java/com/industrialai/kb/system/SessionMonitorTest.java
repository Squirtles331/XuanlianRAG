package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.industrialai.kb.system.SessionMonitor.Policy;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/** 使用可控时钟验证会话边界。全部身份为合成值，失败断言不打印凭据。 */
class SessionMonitorTest {

    private static final String ADMIN = UUID.randomUUID().toString();
    private static final String GUEST = UUID.randomUUID().toString();
    private static final Policy SHORT = new Policy(1, 5, 2, 3, 10);
    private final TestClock clock = new TestClock();
    private final SessionMonitor monitor = new SessionMonitor(clock);

    @Test
    void clientBindingSurvivesPolicyUpdatesAndEnforcesTighterLimits() {
        var browser = monitor.login(ADMIN, "甲");
        var terminal = monitor.login(ADMIN, "甲", "terminal");
        var mobile = monitor.login(GUEST, "乙", "mobile");
        reject(401, () -> monitor.require(ADMIN, terminal, "web"));
        reject(401, () -> monitor.require(ADMIN, browser, "terminal"));
        var clients = List.of(ClientPolicy.DEFAULTS.get(0), new ClientPolicy("mobile", false, 20, 120),
                new ClientPolicy("terminal", true, 1, 2));
        monitor.configure(Policy.defaults(), clients);
        reject(401, () -> monitor.require(GUEST, mobile, "mobile"));
        reject(403, () -> monitor.login(GUEST, "乙", "mobile"));
        assertThat(monitor.view(browser).sessions()).extracting(SessionMonitor.Online::client)
                .containsExactly("web", "terminal");
        clock.advance(55);
        monitor.require(ADMIN, terminal, "terminal");
        clock.advance(55);
        monitor.require(ADMIN, terminal, "terminal");
        clock.advance(10);
        reject(401, () -> monitor.require(ADMIN, terminal, "terminal"));
        monitor.require(ADMIN, browser);
        monitor.configure(SHORT, ClientPolicy.DEFAULTS);
        reject(401, () -> monitor.require(GUEST, mobile, "mobile"));
        clock.advance(60);
        reject(401, () -> monitor.require(ADMIN, browser));
    }

    @Test
    void bindsIndependentSecretsAndDoesNotAcceptPublicIdsOrCrossUserLogouts() {
        String first = monitor.login(ADMIN, "甲");
        String second = monitor.login(ADMIN, "甲");
        String other = monitor.login(GUEST, "乙");
        assertThat(first.equals(second)).isFalse();
        var rows = monitor.view(first).sessions();
        assertThat(rows).hasSize(3);
        assertThat(rows.get(0).actor()).isEqualTo(rows.get(1).actor()).isNotEqualTo(rows.get(2).actor());
        assertThat(rows.get(0).current()).isTrue();
        assertThat(rows.get(1).current()).isFalse();
        reject(401, () -> monitor.require(null, first));
        reject(401, () -> monitor.require(ADMIN, null));
        reject(401, () -> monitor.require(ADMIN, rows.get(0).publicId()));
        reject(401, () -> monitor.require(GUEST, first));
        reject(401, () -> monitor.logout(ADMIN, other));
        monitor.require(GUEST, other);
        monitor.logout(ADMIN, second);
        reject(401, () -> monitor.require(ADMIN, second));
        monitor.require(ADMIN, first);
        reject(401, () -> new SessionMonitor(clock).require(ADMIN, first));
    }

    @Test
    void kickingOnlyEndsSelectedSessionAndRevocationEndsAllSessionsOfOneUser() {
        String current = monitor.login(ADMIN, "甲");
        String selected = monitor.login(GUEST, "乙");
        String retained = monitor.login(GUEST, "乙");
        var rows = monitor.view(current).sessions();
        reject(409, () -> monitor.kick(rows.get(0).publicId(), current));
        reject(401, () -> monitor.kick(rows.get(1).publicId(), "invalid"));
        monitor.kick(rows.get(1).publicId(), current);
        reject(404, () -> monitor.kick(rows.get(1).publicId(), current));
        reject(401, () -> monitor.require(GUEST, selected));
        monitor.require(GUEST, retained);
        String fresh = monitor.login(GUEST, "乙");
        monitor.revoke(GUEST);
        reject(401, () -> monitor.require(GUEST, retained));
        reject(401, () -> monitor.require(GUEST, fresh));
        assertThat(monitor.view(current).sessions()).hasSize(1);
    }

    @Test
    void failedSubjectCheckDoesNotRefreshIdleTimeout() {
        monitor.configure(SHORT);
        String secret = monitor.login(GUEST, "乙");
        clock.advance(59);
        reject(401, () -> monitor.require(ADMIN, secret));
        clock.advance(1);
        reject(401, () -> monitor.require(GUEST, secret));
    }

    @Test
    void activityExtendsIdleButCannotExceedTheAbsoluteDeadline() {
        monitor.configure(SHORT);
        String secret = monitor.login(ADMIN, "甲");
        Instant deadline = clock.instant().plusSeconds(300);
        for (int i = 0; i < 5; i++) {
            clock.advance(59);
            monitor.require(ADMIN, secret);
        }
        var row = monitor.view(secret).sessions().get(0);
        assertThat(row.expiresAt()).isEqualTo(deadline.toString());
        assertThat(row.lastActiveAt()).isEqualTo(clock.instant().toString());
        clock.advance(5);
        reject(401, () -> monitor.require(ADMIN, secret));
    }

    @Test
    void policyChangesApplyImmediatelyWithoutRestoringExpiredSessions() {
        String oldest = monitor.login(ADMIN, "甲");
        String second = monitor.login(ADMIN, "甲");
        String third = monitor.login(ADMIN, "甲");
        monitor.configure(SHORT);
        reject(401, () -> monitor.require(ADMIN, oldest));
        String newest = monitor.login(ADMIN, "甲");
        reject(401, () -> monitor.require(ADMIN, second));
        monitor.require(ADMIN, third);
        monitor.require(ADMIN, newest);
        clock.advance(60);
        monitor.configure(Policy.defaults());
        reject(401, () -> monitor.require(ADMIN, newest));
        String guest = monitor.login(GUEST, "乙");
        clock.advance(60);
        monitor.configure(SHORT);
        reject(401, () -> monitor.require(GUEST, guest));
    }

    @Test
    void lockoutOnlyAffectsNewLoginsAndCannotBeExtendedByBlockedRequests() {
        monitor.configure(SHORT);
        monitor.loginFailed();
        monitor.loginFailed();
        String active = monitor.login(ADMIN, "甲");
        for (int i = 0; i < SHORT.failureLimit(); i++) {
            monitor.beforeLogin();
            monitor.loginFailed();
        }
        reject(429, monitor::beforeLogin);
        monitor.require(ADMIN, active);
        clock.advance(9);
        reject(429, () -> monitor.login(GUEST, "乙"));
        monitor.loginFailed();
        monitor.configure(SHORT);
        clock.advance(1);
        monitor.beforeLogin();
        monitor.loginFailed();
        monitor.beforeLogin();
        monitor.login(GUEST, "乙");
    }

    @Test
    void concurrentLoginsRespectOneSessionPerUser() throws Exception {
        monitor.configure(new Policy(5, 5, 1, 3, 10));
        var executor = Executors.newFixedThreadPool(2);
        var start = new CountDownLatch(1);
        try {
            var one = executor.submit(() -> { start.await(); return monitor.login(GUEST, "乙"); });
            var two = executor.submit(() -> { start.await(); return monitor.login(GUEST, "乙"); });
            start.countDown();
            String current = monitor.login(ADMIN, "甲");
            int active = 0;
            for (String secret : List.of(one.get(5, TimeUnit.SECONDS), two.get(5, TimeUnit.SECONDS))) {
                try {
                    monitor.require(GUEST, secret);
                    active++;
                } catch (SystemFailure invalid) {
                    assertThat(invalid.status).isEqualTo(401);
                }
            }
            assertThat(active).isOne();
            assertThat(monitor.view(current).sessions()).hasSize(2);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void onlyExportsSafeFieldsAndRetainsTheMostRecentFiveHundredEvents() throws Exception {
        String secret = monitor.login(ADMIN, "合成姓名");
        String trace = UUID.randomUUID().toString();
        monitor.track(null, "POST", "login", "UNAUTHENTICATED", trace, 12);
        monitor.track(ADMIN, "GET", "users", "OK", trace, 1);
        monitor.track(ADMIN, "合成正文", "/synthetic/private", secret, ADMIN, -1);
        var view = monitor.view(secret);
        var event = view.logs().get(0);
        assertThat(event.method()).isEqualTo("UNKNOWN");
        assertThat(event.resource()).isEqualTo("unknown");
        assertThat(event.decision()).isEqualTo("UNKNOWN");
        assertThat(event.traceId()).isEmpty();
        assertThat(event.elapsedMs()).isZero();
        assertThat(view.logs().get(1).traceId()).isEqualTo(trace);
        assertThat(view.logs().get(1).actor()).isEqualTo(view.sessions().get(0).actor());
        assertThat(view.logs().get(2).actor()).isEqualTo("未登录");
        String json = new ObjectMapper().writeValueAsString(view);
        for (String sensitive : List.of(ADMIN, secret, "合成姓名", "合成正文", "/synthetic/private")) {
            assertThat(json.contains(sensitive)).isFalse();
        }
        for (int i = 0; i < 500; i++) {
            monitor.track(ADMIN, "GET", "snapshot", "OK", trace, i);
        }
        assertThat(view.logs()).hasSize(3);
        var newest = monitor.view(secret).logs();
        assertThat(newest).hasSize(500);
        assertThat(newest.get(0).sequence()).isEqualTo(503);
        assertThat(newest.get(499).sequence()).isEqualTo(4);
    }

    @ParameterizedTest
    @CsvSource({
        "0,5,1,3,10", "6,5,1,3,10", "1,4,1,3,10", "1,481,1,3,10", "1,5,0,3,10",
        "1,5,11,3,10", "1,5,1,2,10", "1,5,1,11,10", "1,5,1,3,9", "1,5,1,3,301"
    })
    void rejectsInvalidPolicy(int idle, int lifetime, int concurrent, int failures, int lock) {
        reject(422, () -> monitor.configure(new Policy(idle, lifetime, concurrent, failures, lock)));
    }

    private static void reject(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                error -> assertThat(error.status).isEqualTo(status));
    }

    private static final class TestClock extends Clock {
        private Instant time = Instant.parse("2026-12-30T00:00:00Z");

        void advance(int seconds) {
            time = time.plusSeconds(seconds);
        }

        @Override
        public Instant instant() {
            return time;
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return Clock.fixed(time, zone);
        }
    }
}
