package com.industrialai.kb.system;

import static java.nio.file.LinkOption.NOFOLLOW_LINKS;
import static java.nio.file.StandardCopyOption.ATOMIC_MOVE;
import static java.nio.file.StandardCopyOption.REPLACE_EXISTING;
import static java.nio.file.StandardOpenOption.CREATE;
import static java.nio.file.StandardOpenOption.WRITE;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntryType;
import java.nio.file.attribute.AclFileAttributeView;
import java.nio.file.attribute.BasicFileAttributes;
import java.nio.file.attribute.UserPrincipal;

/**
 * 保存单个本机系统管理快照。
 *
 * <p>装配方先通过 DevAccess 校验 Windows 本机卷、进程用户和私有凭据目录。
 * 本类只读写该目录下固定的状态和锁文件，数据内容与版本冲突由业务层判断。
 */
public final class LocalSystemStore implements AutoCloseable {

    static final int LIMIT = 4 * 1024 * 1024;
    private final Path directory;
    private final Path registry;
    private final Path state;
    private final Path marker;
    private final UserPrincipal owner;
    private final FileLock lock;
    private boolean initialized;

    /**
     * 在读取任何业务状态前独占整个目录的写入权。
     *
     * <p>只接受已经验证的私有目录及其直属登记文件。配置冲突、锁已占用或权限不明时拒绝启动。
     */
    public LocalSystemStore(Path directory, Path registryFile) {
        try {
            // 在读取目录元数据之前排除 UNC 路径，避免配置错误触发网络访问。
            if (!directory.isAbsolute() || !directory.getRoot().toString().matches("[A-Za-z]:\\\\")
                    || directory.getNameCount() == 0 || !directory.equals(directory.normalize())
                    || !directory.equals(registryFile.getParent()) || !registryFile.equals(registryFile.normalize())) {
                throw unavailable();
            }
            this.directory = directory;
            registry = registryFile;
            state = directory.resolve("system-state.json");
            marker = directory.resolve("system-state.lock");
            if (registry.equals(state) || registry.equals(marker)) {
                throw unavailable();
            }
            checkAncestors();
            owner = Files.getOwner(directory, NOFOLLOW_LINKS);
            checkOwner(directory);
            inspect(registry, false);
            inspect(marker, true);
            lock = acquire();
        } catch (IOException | RuntimeException failure) {
            throw unavailable();
        }
    }

    private FileLock acquire() throws IOException {
        FileChannel channel = FileChannel.open(marker, CREATE, WRITE, NOFOLLOW_LINKS);
        try {
            FileLock acquired = channel.tryLock();
            if (acquired == null) {
                throw unavailable();
            }
            inspect(marker, false);
            initialized = inspect(state, true);
            return acquired;
        } catch (IOException | RuntimeException failure) {
            channel.close();
            throw failure;
        }
    }

    /** 只有首次尚未创建快照才能返回空值。已加载的快照丢失时不能自动重置业务数据。 */
    synchronized byte[] read() {
        try {
            if (!checkFiles()) {
                return null;
            }
            try (var input = Files.newInputStream(state, NOFOLLOW_LINKS)) {
                byte[] bytes = input.readNBytes(LIMIT + 1);
                checkSize(bytes.length);
                return bytes;
            }
        } catch (IOException | RuntimeException failure) {
            throw unavailable();
        }
    }

    /**
     * 使用同目录的私有临时文件发布完整快照。
     *
     * <p>写入前检查继承权限，刷盘并关闭文件后再提交。原子移动不可用时保留原始文件。
     */
    synchronized void write(byte[] bytes) {
        try {
            checkSize(bytes.length);
            if (checkFiles()) {
                checkSize(Files.readAttributes(state, BasicFileAttributes.class, NOFOLLOW_LINKS).size());
            }
            Path pending = Files.createTempFile(directory, ".system-state-", ".tmp");
            boolean committed = false;
            try {
                inspect(pending, false);
                try (FileChannel channel = FileChannel.open(pending, WRITE, NOFOLLOW_LINKS)) {
                    ByteBuffer data = ByteBuffer.wrap(bytes);
                    while (data.hasRemaining()) {
                        channel.write(data);
                    }
                    channel.force(true);
                }
                Files.move(pending, state, ATOMIC_MOVE, REPLACE_EXISTING);
                committed = true;
                initialized = true;
            } finally {
                if (!committed) {
                    Files.deleteIfExists(pending);
                }
            }
        } catch (IOException | RuntimeException failure) {
            throw unavailable();
        }
    }

    private boolean checkFiles() throws IOException {
        if (!lock.isValid()) {
            throw unavailable();
        }
        checkAncestors();
        checkOwner(directory);
        inspect(registry, false);
        inspect(marker, false);
        initialized = inspect(state, !initialized);
        return initialized;
    }

    // Windows 的目录联接在 NOFOLLOW_LINKS 下可能同时是目录和特殊文件，不能只查符号链接。
    private void checkAncestors() throws IOException {
        Path current = directory.getRoot();
        for (Path component : directory) {
            current = current.resolve(component);
            var attributes = Files.readAttributes(current, BasicFileAttributes.class, NOFOLLOW_LINKS);
            if (!attributes.isDirectory() || attributes.isSymbolicLink() || attributes.isOther()) {
                throw unavailable();
            }
        }
    }

    private boolean inspect(Path file, boolean optional) throws IOException {
        BasicFileAttributes attributes;
        try {
            attributes = Files.readAttributes(file, BasicFileAttributes.class, NOFOLLOW_LINKS);
        } catch (NoSuchFileException absent) {
            if (optional) {
                return false;
            }
            throw absent;
        }
        if (!attributes.isRegularFile() || attributes.isOther() || attributes.isSymbolicLink()
                || (!file.equals(registry) && Files.isSameFile(file, registry))
                || (file.equals(state) && Files.isSameFile(file, marker))
                || (file.equals(marker) && attributes.size() != 0)) {
            throw unavailable();
        }
        checkOwner(file);
        return true;
    }

    private void checkOwner(Path path) throws IOException {
        var view = Files.getFileAttributeView(path, AclFileAttributeView.class, NOFOLLOW_LINKS);
        if (view == null || !owner.equals(view.getOwner())) {
            throw unavailable();
        }
        boolean allowed = false;
        for (var entry : view.getAcl()) {
            if (entry.type() == AclEntryType.ALLOW && entry.principal().equals(owner)) {
                allowed = true;
            } else if (entry.type() != AclEntryType.DENY) {
                throw unavailable();
            }
        }
        if (!allowed) {
            throw unavailable();
        }
    }

    private static void checkSize(long size) {
        if (size <= 0 || size > LIMIT) {
            throw unavailable();
        }
    }

    private static IllegalStateException unavailable() {
        return new IllegalStateException("本机系统管理存储不可用");
    }

    /** 关闭通道同时释放进程锁，保留空锁文件，避免并发重启时出现两份独立的锁。 */
    @Override
    public synchronized void close() {
        try {
            lock.channel().close();
        } catch (IOException | RuntimeException failure) {
            throw unavailable();
        }
    }
}
