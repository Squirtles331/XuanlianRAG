package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import javax.imageio.ImageIO;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.AccountGuard.Password;
import com.industrialai.kb.system.AccountGuard.Policy;
import com.industrialai.kb.system.AccountGuard.Reset;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/**
 * 使用临时虚构主体、随测试生成的口令和可控时钟核对登录边界。
 * 不访问真实登记，不使用等待来判断失效时间，也不在断言失败时回显凭据。
 */
class AccountGuardTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Instant NOW = Instant.parse("2026-12-30T00:00:00Z");
    private static final String OWNER = UUID.randomUUID().toString();
    private static final String MEMBER = UUID.randomUUID().toString();
    private final TestClock clock = new TestClock();
    private final SessionMonitor monitor = new SessionMonitor(clock);
    private SystemState space = SystemState.initial(OWNER);

    @Test
    void setsAndChangesPasswordsAndRejectsReuseWithoutCommittingInvalidUpdates() throws Exception {
        String first = generated();
        String second = generated();
        AccountGuard.verify(space.accounts(), OWNER, "");
        assertThat(AccountGuard.view(space.accounts(), OWNER, true, NOW).configured()).isFalse();
        change(OWNER, "password", null, new Password("", first));
        AccountGuard.verify(space.accounts(), OWNER, first);
        reject(401, () -> change(OWNER, "password", null, new Password(second, first)));
        reject(422, () -> change(OWNER, "password", null, new Password(first, first)));
        clock.advance(60);
        change(OWNER, "password", null, new Password(first, second));
        var saved = space;
        reject(401, () -> AccountGuard.verify(space.accounts(), OWNER, first));
        reject(422, () -> change(OWNER, "password", null, new Password(second, first)));
        assertThat(space).isSameAs(saved);
        AccountGuard.verify(space.accounts(), OWNER, second);
        var entry = space.accounts().entries().get(OWNER);
        assertThat(entry.hashes()).hasSize(2);
        assertThat(entry.hashes().get(0).salt().equals(entry.hashes().get(1).salt())).isFalse();
        assertThat(entry.changedAt()).isEqualTo(clock.instant().toString());
        var encoded = JSON.writeValueAsString(space.accounts());
        assertThat(encoded.contains(first) || encoded.contains(second)).isFalse();
        var view = JSON.writeValueAsString(AccountGuard.view(space.accounts(), OWNER, true, NOW));
        assertThat(view).doesNotContain("hashes", "salt", "entries");
        for (var h : entry.hashes()) {
            assertThat(view.contains(h.value()) || view.contains(h.salt())).isFalse();
            assertThat(h.toString().contains(h.value()) || h.toString().contains(h.salt())).isFalse();
        }
        assertThat(new Password(first, second).toString().contains(first)).isFalse();
        assertThat(new Reset(second).toString().contains(second)).isFalse();
    }

    @Test
    void rejectsBadPasswordsAndUnexpectedFieldsBeforeFirstSetup() {
        for (String weak : List.of("", "abc1", "1".repeat(12), "a".repeat(12), "A1 " + "a".repeat(12),
                generated() + "\n", "a".repeat(128) + "1")) {
            reject(422, () -> change(OWNER, "password", null, new Password("", weak)));
        }
        reject(401, () -> change(OWNER, "password", null, new Password(generated(), generated())));
        var body = JSON.createObjectNode().put("current", "").put("replacement", generated()).put("temporary", false);
        reject(422, () -> change(OWNER, "password", null, body));
        assertThat(space.accounts().entries()).isEmpty();
    }

    @Test
    void usesCurrentPolicyForExpiryIncludingTheExactDeadlineAndClockRollback() {
        change(OWNER, "password", null, new Password("", generated()));
        var entry = space.accounts().entries().get(OWNER);
        var policy = new Policy(14, 1, 4, 5, 120, true);
        change(OWNER, "accountPolicy", null, policy);
        assertThat(entry.expired(policy, NOW.minusSeconds(1))).isTrue();
        assertThat(entry.expired(policy, NOW.plusSeconds(86399))).isFalse();
        assertThat(entry.expired(policy, NOW.plusSeconds(86400))).isTrue();
        var view = AccountGuard.view(space.accounts(), OWNER, true, NOW);
        assertThat(view.policy()).isEqualTo(policy);
        assertThat(view.expiresAt()).isEqualTo(NOW.plusSeconds(86400).toString());
        apply(OWNER, "DELETE", "accountPolicy", null, null);
        assertThat(space.accounts().policy()).isEqualTo(AccountGuard.DEFAULTS);
        assertThat(entry.expired(space.accounts().policy(), NOW.plusSeconds(86400))).isFalse();
    }

    @Test
    void onlyOwnerMayResetARegisteredMemberAndTemporarySecretMustBeReplaced() {
        String temporary = generated();
        changeMember();
        reject(404, () -> change(OWNER, "resets", OWNER, new Reset(temporary)));
        reject(404, () -> change(OWNER, "resets", UUID.randomUUID().toString(), new Reset(temporary)));
        var memberView = new SystemPolicy(space, OWNER).view(MEMBER, null, NOW);
        reject(403, () -> SystemChanges.authorize(memberView, "resets"));
        reject(403, () -> SystemChanges.authorize(memberView, "accountPolicy"));
        reject(404, () -> change(MEMBER, "resets", MEMBER, new Reset(temporary)));
        change(OWNER, "resets", MEMBER, new Reset(temporary));
        var entry = space.accounts().entries().get(MEMBER);
        assertThat(entry.temporary()).isTrue();
        assertThat(entry.expired(space.accounts().policy(), NOW)).isTrue();
        assertThat(AccountGuard.view(space.accounts(), MEMBER, false, NOW).policy()).isNull();
        String own = generated();
        change(MEMBER, "password", null, new Password(temporary, own));
        assertThat(space.accounts().entries().get(MEMBER).expired(space.accounts().policy(), NOW)).isFalse();
        reject(401, () -> AccountGuard.verify(space.accounts(), MEMBER, temporary));
        AccountGuard.verify(space.accounts(), MEMBER, own);
        apply(OWNER, "DELETE", "users", MEMBER, null);
        assertThat(space.accounts().entries()).isEmpty();
        changeMember();
        AccountGuard.verify(space.accounts(), MEMBER, "");
    }

    @Test
    void validatesAccountPolicyAndBindingsWhenLoadingSnapshots() {
        var valid = new Policy(10, 1, 1, 3, 10, false);
        change(OWNER, "accountPolicy", null, valid);
        for (var invalid : List.of(new Policy(9, 1, 1, 3, 10, false), new Policy(65, 1, 1, 3, 10, false),
                new Policy(10, 0, 1, 3, 10, false), new Policy(10, 366, 1, 3, 10, false),
                new Policy(10, 1, 0, 3, 10, false), new Policy(10, 1, 6, 3, 10, false),
                new Policy(10, 1, 1, 2, 10, false), new Policy(10, 1, 1, 11, 10, false),
                new Policy(10, 1, 1, 3, 9, false), new Policy(10, 1, 1, 3, 901, false))) {
            reject(422, () -> change(OWNER, "accountPolicy", null, invalid));
        }
        assertThat(space.accounts().policy()).isEqualTo(valid);
        change(OWNER, "password", null, new Password("", generated()));
        ObjectNode unknown = JSON.valueToTree(space);
        var entries = (ObjectNode) unknown.at("/accounts/entries");
        entries.set(MEMBER, entries.remove(OWNER));
        reject(422, () -> AccountGuard.validate(SystemService.parse(unknown, SystemState.class)));
        ObjectNode malformed = JSON.valueToTree(space);
        ((ObjectNode) malformed.at("/accounts/entries/" + OWNER + "/hashes/0")).put("salt", "malformed");
        reject(422, () -> AccountGuard.validate(SystemService.parse(malformed, SystemState.class)));
    }

    @Test
    void locksOnlyTheAffectedActorAndClearsAttemptsOnSuccessOrAtTheDeadline() {
        var guard = new AccountGuard();
        var policy = new Policy(12, 90, 3, 3, 10, false);
        guard.failure(OWNER, policy, NOW);
        guard.failure(OWNER, policy, NOW);
        guard.check(OWNER, NOW);
        guard.clear(OWNER);
        for (int i = 0; i < 3; i++) {
            guard.check(OWNER, NOW);
            guard.failure(OWNER, policy, NOW);
        }
        guard.check(MEMBER, NOW);
        reject(429, () -> guard.check(OWNER, NOW));
        reject(429, () -> guard.check(OWNER, NOW.plusSeconds(9)));
        guard.check(OWNER, NOW.plusSeconds(10));
        guard.failure(OWNER, policy, NOW.plusSeconds(10));
        guard.check(OWNER, NOW.plusSeconds(10));
    }

    @Test
    void challengesHaveAnImageAndAreConsumedByBothCorrectAndIncorrectAnswers() throws Exception {
        var challenges = new LoginChallenge(() -> 12345);
        assertThat(challenges.create(false, NOW)).isEqualTo(new LoginChallenge.View(false, "", ""));
        var first = challenges.create(true, NOW);
        assertThat(first.enabled()).isTrue();
        assertThat(first.id()).isNotEmpty();
        var image = ImageIO.read(new ByteArrayInputStream(Base64.getDecoder().decode(first.png())));
        assertThat(image.getWidth()).isPositive();
        assertThat(image.getHeight()).isPositive();
        challenges.verify(first.id(), "12345", NOW.plusSeconds(119));
        reject(422, () -> challenges.verify(first.id(), "12345", NOW.plusSeconds(119)));
        var second = challenges.create(true, NOW);
        reject(422, () -> challenges.verify(second.id(), "00000", NOW));
        reject(422, () -> challenges.verify(second.id(), "12345", NOW));
    }

    @Test
    void challengesExpireAtTwoMinutesAndClearingInvalidatesOutstandingImages() {
        var challenges = new LoginChallenge(() -> 98765);
        var expired = challenges.create(true, NOW);
        reject(422, () -> challenges.verify(expired.id(), "98765", NOW.plusSeconds(120)));
        var pending = challenges.create(true, NOW);
        challenges.clear();
        reject(422, () -> challenges.verify(pending.id(), "98765", NOW));
    }

    @Test
    void refreshRotatesBothSecretsOnlyForTheBoundSubjectAndClient() {
        var first = monitor.issue(OWNER, "本机用户", "terminal");
        String publicId = monitor.sessionId(OWNER, first.access());
        reject(401, () -> monitor.refresh(MEMBER, "terminal", first.refresh()));
        reject(401, () -> monitor.refresh(OWNER, "web", first.refresh()));
        reject(401, () -> monitor.refresh(OWNER, "terminal", first.access()));
        reject(401, () -> monitor.require(OWNER, first.refresh(), "terminal"));
        var next = monitor.refresh(OWNER, "terminal", first.refresh());
        reject(401, () -> monitor.require(OWNER, first.access(), "terminal"));
        reject(401, () -> monitor.refresh(OWNER, "terminal", first.refresh()));
        monitor.require(OWNER, next.access(), "terminal");
        assertThat(monitor.sessionId(OWNER, next.access())).isEqualTo(publicId);
        assertThat(next.refresh().equals(first.refresh()) || next.access().equals(first.access())).isFalse();
        assertThat(next.toString().contains(next.access()) || next.toString().contains(next.refresh())).isFalse();
        monitor.logout(OWNER, next.access());
        reject(401, () -> monitor.refresh(OWNER, "terminal", next.refresh()));
    }

    @Test
    void rotationUpdatesIdleDeadlineButNeverExtendsAbsoluteSessionLength() {
        monitor.configure(new SessionMonitor.Policy(2, 5, 1, 3, 10));
        var issued = monitor.issue(OWNER, "管理员", "web");
        clock.advance(110);
        var first = monitor.refresh(OWNER, "web", issued.refresh());
        clock.advance(110);
        var second = monitor.refresh(OWNER, "web", first.refresh());
        var current = monitor.view(second.access()).sessions().get(0);
        assertThat(current.loginAt()).isEqualTo(NOW.toString());
        assertThat(current.expiresAt()).isEqualTo(NOW.plusSeconds(300).toString());
        clock.advance(80);
        reject(401, () -> monitor.refresh(OWNER, "web", second.refresh()));
        reject(401, () -> monitor.require(OWNER, second.access()));
        var idle = monitor.issue(MEMBER, "普通用户", "web");
        clock.advance(120);
        reject(401, () -> monitor.refresh(MEMBER, "web", idle.refresh()));
    }

    @Test
    void simultaneousRefreshHasExactlyOneWinner() throws Exception {
        var issued = monitor.issue(OWNER, "管理员", "web");
        var start = new CountDownLatch(1);
        var pool = Executors.newFixedThreadPool(2);
        try {
            var attempts = List.of(1, 2).stream().map(index -> pool.submit(() -> {
                start.await();
                try {
                    return monitor.refresh(OWNER, "web", issued.refresh());
                } catch (SystemFailure rejected) {
                    assertThat(rejected.status).isEqualTo(401);
                    return null;
                }
            })).toList();
            start.countDown();
            int winners = 0;
            for (var attempt : attempts) {
                var tokens = attempt.get(5, TimeUnit.SECONDS);
                if (tokens != null) {
                    monitor.require(OWNER, tokens.access());
                    winners++;
                }
            }
            assertThat(winners).isOne();
        } finally {
            pool.shutdownNow();
        }
    }

    private static String generated() {
        return UUID.randomUUID() + "x7";
    }

    private void changeMember() {
        apply(OWNER, "POST", "users", null, new SystemState.User(MEMBER, "合成成员", "", List.of(), true));
    }

    private void change(String actor, String section, String id, Object body) {
        apply(actor, "PUT", section, id, body);
    }

    private void apply(String actor, String method, String section, String id, Object body) {
        var result = SystemChanges.apply(space, actor, method, section, id, body == null ? null : JSON.valueToTree(body),
                clock.instant());
        var candidate = SystemService.parse(result.tree(), SystemState.class);
        AccountGuard.validate(candidate);
        space = candidate;
    }

    private static void reject(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }

    private static final class TestClock extends Clock {
        private Instant now = NOW;

        private void advance(int seconds) {
            now = now.plusSeconds(seconds);
        }

        @Override
        public Instant instant() {
            return now;
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return Clock.fixed(now, zone);
        }
    }
}
