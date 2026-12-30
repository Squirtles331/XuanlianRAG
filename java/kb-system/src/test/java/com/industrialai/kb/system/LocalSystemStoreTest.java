package com.industrialai.kb.system;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.concurrent.TimeUnit;

import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/**
 * 使用独立 NTFS 临时目录验证文件锁、访问控制与故障恢复。
 *
 * <p>凭据文件只包含合成标记。测试不读取本机开发配置，不启动业务服务。
 */
class LocalSystemStoreTest {

    private static final int LIMIT = 2 * 1024 * 1024;
    private static final String PRIVATE = "synthetic-private-marker";

    @TempDir
    Path temporary;
    private Path directory;
    private Path registry;
    private Path state;

    @BeforeEach
    void preparePrivateDirectory() throws IOException {
        directory = Files.createDirectory(temporary.resolve("private"));
        var view = Files.getFileAttributeView(directory, AclFileAttributeView.class);
        view.setAcl(List.of(AclEntry.newBuilder().setPrincipal(view.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class))
                .setFlags(FILE_INHERIT, DIRECTORY_INHERIT).build()));
        registry = Files.writeString(directory.resolve("registry.json"), PRIVATE);
        state = directory.resolve("system-state.json");
    }

    @Test
    void persistsOnlyCompleteSnapshotsAcrossReopen() throws IOException {
        var boundary = new byte[LIMIT];
        boundary[LIMIT - 1] = 42;
        try (var store = new LocalSystemStore(directory, registry)) {
            assertThat(store.read()).isNull();
            store.write(boundary);
            assertThat(store.read()).isEqualTo(boundary);
            unavailable(() -> store.write(new byte[LIMIT + 1]));
            unavailable(() -> store.write(new byte[0]));
            assertThat(store.read()).isEqualTo(boundary);
            store.write(new byte[]{1, 2, 3});
        }
        try (var reopened = new LocalSystemStore(directory, registry)) {
            assertThat(reopened.read()).isEqualTo(new byte[]{1, 2, 3});
        }
        assertThat(Files.readString(registry)).isEqualTo(PRIVATE);
        assertNoPendingFile();
    }

    @Test
    void holdsExclusiveLockUntilClosedAndRejectsFurtherUse() {
        var store = new LocalSystemStore(directory, registry);
        try (store) {
            unavailable(() -> new LocalSystemStore(directory, registry));
            store.write(new byte[]{5});
        }
        store.close();
        unavailable(store::read);
        unavailable(() -> store.write(new byte[]{6}));
        try (var reopened = new LocalSystemStore(directory, registry)) {
            assertThat(reopened.read()).isEqualTo(new byte[]{5});
        }
    }

    @Test
    void failedReplaceRetainsPreviousStateAndRemovesPendingFile() throws IOException {
        try (var store = new LocalSystemStore(directory, registry)) {
            store.write(new byte[]{1});
            Files.setAttribute(state, "dos:readonly", true);
            try {
                unavailable(() -> store.write(new byte[]{2}));
                assertThat(store.read()).isEqualTo(new byte[]{1});
                assertNoPendingFile();
            } finally {
                Files.setAttribute(state, "dos:readonly", false);
            }
            store.write(new byte[]{3});
            assertThat(store.read()).isEqualTo(new byte[]{3});
        }
    }

    @Test
    void missingOrCorruptSnapshotMustNotResetExistingState() throws IOException {
        try (var store = new LocalSystemStore(directory, registry)) {
            store.write(new byte[]{1});
            for (int size : new int[]{0, LIMIT + 1}) {
                Files.write(state, new byte[size]);
                unavailable(store::read);
                unavailable(() -> store.write(new byte[]{2}));
                assertThat(Files.size(state)).isEqualTo(size);
            }
            Files.delete(state);
            unavailable(store::read);
            unavailable(() -> store.write(new byte[]{2}));
            assertThat(state).doesNotExist();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"system-state.json", "system-state.lock"})
    void refusesReservedNamesAndHardLinksToRegistry(String name) throws IOException {
        Path reserved = directory.resolve(name);
        unavailable(() -> new LocalSystemStore(directory, reserved));
        Files.createLink(reserved, registry);
        unavailable(() -> new LocalSystemStore(directory, registry));
        assertThat(Files.readString(registry)).isEqualTo(PRIVATE);
        Files.delete(reserved);
        // 构造失败后须能立刻取得同一把锁。
        try (var store = new LocalSystemStore(directory, registry)) {
            assertThat(store.read()).isNull();
        }
    }

    @Test
    void rejectsRegistryOutsideDirectoryAndDirectoryJunction() throws Exception {
        unavailable(() -> new LocalSystemStore(directory, temporary.resolve("outside.json")));
        unavailable(() -> new LocalSystemStore(directory, directory.resolve("..").resolve("private/registry.json")));
        var junction = temporary.resolve("junction");
        Process link = new ProcessBuilder("cmd.exe", "/d", "/c", "mklink", "/J", junction.toString(),
                directory.toString()).redirectOutput(ProcessBuilder.Redirect.DISCARD)
                .redirectError(ProcessBuilder.Redirect.DISCARD).start();
        try {
            assertThat(link.waitFor(5, TimeUnit.SECONDS)).isTrue();
            assertThat(link.exitValue()).isZero();
            unavailable(() -> new LocalSystemStore(junction, junction.resolve("registry.json")));
        } finally {
            if (link.isAlive()) {
                link.destroyForcibly();
            }
            Files.deleteIfExists(junction);
        }
    }

    @Test
    void refusesStateWithBroaderPermissionsOnNextOperation() throws IOException {
        try (var store = new LocalSystemStore(directory, registry)) {
            store.write(new byte[]{1});
            var view = Files.getFileAttributeView(state, AclFileAttributeView.class);
            var rules = new ArrayList<>(view.getAcl());
            var everyone = state.getFileSystem().getUserPrincipalLookupService().lookupPrincipalByName("Everyone");
            rules.add(AclEntry.newBuilder().setType(ALLOW).setPrincipal(everyone)
                    .setPermissions(AclEntryPermission.READ_DATA).build());
            view.setAcl(rules);
            unavailable(store::read);
            unavailable(() -> store.write(new byte[]{2}));
            assertThat(Files.readAllBytes(state)).isEqualTo(new byte[]{1});
        }
    }

    private void assertNoPendingFile() throws IOException {
        try (var files = Files.list(directory)) {
            assertThat(files).containsExactlyInAnyOrder(registry, state, directory.resolve("system-state.lock"));
        }
    }

    private static void unavailable(ThrowingCallable action) {
        assertThatThrownBy(action).isExactlyInstanceOf(IllegalStateException.class).hasNoCause()
                .hasMessage("本机系统管理存储不可用");
    }
}
