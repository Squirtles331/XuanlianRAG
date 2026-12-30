package com.industrialai.kb.common.security;

import static com.industrialai.kb.support.RegistryFixture.privateDirectory;
import static java.nio.file.attribute.AclEntryPermission.READ_DATA;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.stream.IntStream;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/**
 * 验证 Windows 私有凭据路径边界。
 *
 * <p>文件只含合成标记，检查拒绝发生在读取内容的分支之前。真实 NTFS DACL 和目录
 * junction 由当前 Windows 用户在测试目录中创建。
 */
class PrivateRegistryTest {

    @TempDir
    Path temporary;

    private final List<PrivateRegistry> instances = new ArrayList<>();

    private PrivateRegistry openRegistry(Path directory, Path file) {
        var registry = new PrivateRegistry(directory, file);
        instances.add(registry);
        return registry;
    }

    @AfterEach
    void releaseWorkers() {
        instances.forEach(PrivateRegistry::close);
    }

    @Test
    void rechecksFullLengthAndReplacedFilesAcrossSimultaneousReaders() throws Exception {
        Path directory = privateDirectory(temporary, "private");
        Path file = Files.writeString(directory.resolve("synthetic.json"), "before");
        var registry = openRegistry(directory, file);
        assertThat(registry.read()).isEqualTo("before".getBytes(StandardCharsets.UTF_8));
        var readers = Executors.newFixedThreadPool(4);
        try {
            for (int size : new int[] { PrivateRegistry.LIMIT, 1, 5000, 9 }) {
                byte[] current = new byte[size];
                Arrays.fill(current, (byte) size);
                Path update = Files.write(directory.resolve("pending"), current);
                Files.move(update, file, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
                var checks = IntStream.range(0, 4).mapToObj(index -> readers.submit(registry::read)).toList();
                for (var check : checks) {
                    assertThat(Arrays.equals(current, check.get(4, TimeUnit.SECONDS))).isTrue();
                }
            }
        } finally {
            readers.shutdownNow();
            registry.close();
        }
        assertThatThrownBy(registry::read).isInstanceOf(IOException.class);
    }

    @Test
    void rejectsNetworkOutsideAndNonCanonicalPathsBeforeMetadataAccess() throws IOException {
        Path privateDir = privateDirectory(temporary, "private");
        Path outside = temporary.resolve("outside.json");
        assertThatThrownBy(() -> openRegistry(privateDir, outside))
                .isInstanceOf(IllegalArgumentException.class);
        Path share = Path.of("\\\\no-such-test-host.invalid\\credentials");
        assertThatThrownBy(() -> openRegistry(share, share.resolve("synthetic.json")))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> openRegistry(privateDir, privateDir.resolve("..\\outside.json")))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsUnassignedDriveBeforeOpeningAnyPathComponent() {
        var roots = Arrays.stream(File.listRoots()).map(File::getPath).toList();
        String absent = IntStream.rangeClosed('D', 'Z').mapToObj(drive -> (char) drive + ":\\")
                .filter(drive -> roots.stream().noneMatch(drive::equalsIgnoreCase)).findFirst().orElseThrow();
        Path invalid = Path.of(absent).resolve("synthetic");
        var registry = openRegistry(invalid, invalid.resolve("synthetic.json"));
        assertThatThrownBy(registry::read).isInstanceOf(IOException.class).hasMessageEndingWith("64");
    }

    @Test
    void readsOwnerOnlyFileAndAcceptsAtomicReplacement() throws IOException {
        Path privateDir = privateDirectory(temporary, "private");
        Path file = privateDir.resolve("synthetic.json");
        Files.writeString(file, "before");
        var registry = openRegistry(privateDir, file);
        assertThat(new String(registry.read(), StandardCharsets.UTF_8)).isEqualTo("before");
        Path replacement = Files.writeString(privateDir.resolve("pending"), "after");
        Files.move(replacement, file, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        assertThat(new String(registry.read(), StandardCharsets.UTF_8)).isEqualTo("after");
    }

    @Test
    void rejectsBroaderAclOnRuntimeDirectoryAndOnEachReplacement() throws IOException {
        Path privateDir = privateDirectory(temporary, "private");
        Path file = Files.writeString(privateDir.resolve("synthetic.json"), "private");
        var registry = openRegistry(privateDir, file);
        assertThat(new String(registry.read(), StandardCharsets.UTF_8)).isEqualTo("private");
        Path replacement = Files.createFile(privateDir.resolve("pending"));
        grantOtherReader(replacement);
        Files.move(replacement, file, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        // 内容为空时，读取阶段应报 67。报 66 则证明内容分支尚未进入。
        assertThatThrownBy(registry::read).isInstanceOf(IOException.class).hasMessageEndingWith("66");
        Path ownerOnly = Files.writeString(privateDir.resolve("owner-only"), "owner-only");
        Files.move(ownerOnly, file, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        assertThat(new String(registry.read(), StandardCharsets.UTF_8)).isEqualTo("owner-only");
        grantOtherReader(privateDir);
        assertThatThrownBy(registry::read).isInstanceOf(IOException.class).hasMessageEndingWith("66");
    }

    @Test
    void refusesJunctionAndHardLinkBeforeReadingTarget() throws IOException, InterruptedException {
        Path outside = privateDirectory(temporary, "outside");
        Path target = Files.createFile(outside.resolve("synthetic.json"));
        Path junction = temporary.resolve("junction");
        Process link = new ProcessBuilder("cmd.exe", "/d", "/c", "mklink", "/J", junction.toString(),
                outside.toString()).redirectOutput(ProcessBuilder.Redirect.DISCARD)
                .redirectError(ProcessBuilder.Redirect.DISCARD).start();
        try {
            assertThat(link.waitFor(5, TimeUnit.SECONDS)).isTrue();
            assertThat(link.exitValue()).isZero();
            PrivateRegistry redirected = openRegistry(junction, junction.resolve("synthetic.json"));
            assertThatThrownBy(redirected::read).isInstanceOf(IOException.class).hasMessageEndingWith("65");
        } finally {
            if (link.isAlive()) {
                link.destroyForcibly();
            }
            Files.deleteIfExists(junction);
        }
        Path privateDir = privateDirectory(temporary, "private");
        Path alias = Files.createLink(privateDir.resolve("synthetic.json"), target);
        PrivateRegistry hardLinked = openRegistry(privateDir, alias);
        assertThatThrownBy(hardLinked::read).isInstanceOf(IOException.class).hasMessageEndingWith("65");
    }

    private static void grantOtherReader(Path file) throws IOException {
        AclFileAttributeView view = Files.getFileAttributeView(file, AclFileAttributeView.class);
        var publicGroup = file.getFileSystem().getUserPrincipalLookupService().lookupPrincipalByName("Everyone");
        var rules = new ArrayList<>(view.getAcl());
        rules.add(AclEntry.newBuilder().setType(ALLOW).setPrincipal(publicGroup).setPermissions(READ_DATA).build());
        view.setAcl(rules);
    }
}
