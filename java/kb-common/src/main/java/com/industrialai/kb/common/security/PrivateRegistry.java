package com.industrialai.kb.common.security;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.Base64;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.locks.ReentrantLock;
import java.util.regex.Pattern;

/**
 * 限定本机 Windows 凭据文件的位置，并通过已校验的文件句柄读取。
 *
 * <p>JDK 文件存储类型不能区分映射网络盘。本机 Windows 助手在读取前核对实际卷、
 * 路径各级重解析属性及实际句柄的 DACL；凭据仅通过私有子进程管道返回。
 * <p>助手不可用、超时或元数据不明均失败关闭。
 */
final class PrivateRegistry implements AutoCloseable {

    static final int LIMIT = 16_384;
    private static final String DIRECTORY_ENV = "KB_PRIVATE_DIRECTORY";
    private static final String FILE_ENV = "KB_PRIVATE_REGISTRY";
    private static final Pattern DRIVE_PATH = Pattern.compile("[A-Za-z]:\\\\.*", Pattern.DOTALL);
    private static final Pattern DEVICE = Pattern.compile(
            "(?i)(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:[.].*)?");
    private final Path directory;
    private final Path file;
    private final String executable;
    private final String helper;
    private static final ScheduledThreadPoolExecutor DEADLINES = new ScheduledThreadPoolExecutor(1, action -> {
        Thread timer = new Thread(action, "kb-private-registry-timeout");
        timer.setDaemon(true);
        return timer;
    });
    static {
        DEADLINES.setRemoveOnCancelPolicy(true);
    }
    private final Semaphore checks = new Semaphore(8);
    private final ReentrantLock channel = new ReentrantLock(true);
    private Process worker;
    private boolean closed;
    private boolean firstRead = true;

    PrivateRegistry(Path directory, Path file) {
        this.directory = requireLocalSyntax(directory);
        this.file = requireLocalSyntax(file);
        if (!this.directory.equals(this.file.getParent())) {
            throw new IllegalArgumentException("凭据文件须直接位于专用运行目录");
        }
        if (!System.getProperty("os.name").startsWith("Windows")) {
            throw new IllegalStateException("当前系统没有本地凭据权限校验");
        }
        String systemRoot = System.getenv("SystemRoot");
        if (systemRoot == null) {
            throw new IllegalStateException("Windows 系统目录不可用");
        }
        executable = Path.of(systemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe").toString();
        try (InputStream script = PrivateRegistry.class.getResourceAsStream("/private-registry.ps1")) {
            if (script == null) {
                throw new IllegalStateException("本地凭据检查助手不可用");
            }
            helper = Base64.getEncoder().encodeToString(
                    new String(script.readAllBytes(), StandardCharsets.UTF_8).getBytes(StandardCharsets.UTF_16LE));
        } catch (IOException failure) {
            throw new IllegalStateException("本地凭据检查助手不可用", failure);
        }
    }

    private static Path requireLocalSyntax(Path path) {
        String name = path.toString();
        if (!path.isAbsolute() || path.getNameCount() == 0 || !DRIVE_PATH.matcher(name).matches()
                || name.substring(2).contains(":") || !path.equals(path.normalize())) {
            throw new IllegalArgumentException("凭据目录及文件必须使用规范化的本机盘符路径");
        }
        for (Path component : path) {
            String segment = component.toString();
            if (segment.endsWith(".") || segment.endsWith(" ") || DEVICE.matcher(segment).matches()) {
                throw new IllegalArgumentException("凭据路径包含 Windows 保留名称");
            }
        }
        return path;
    }

    byte[] read() throws IOException {
        if (!checks.tryAcquire()) {
            throw new IOException("本地凭据检查容量已满");
        }
        try {
            // 管道严格一问一答。排队与读取共用两秒限时，不能因复用而接受上一轮的结果。
            long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2);
            if (!channel.tryLock(2, TimeUnit.SECONDS)) {
                throw new IOException("本地凭据检查排队超时");
            }
            try {
                if (closed) {
                    throw new IOException("本地凭据检查已关闭");
                }
                // DevAccess 构造期间第一次读取要启动 Windows PowerShell 并编译句柄检查器。
                // 只为这一次冷启动额外预留六秒。此后即使助手崩溃重建，认证仍受两秒总时限约束。
                if (firstRead) {
                    firstRead = false;
                    deadline += TimeUnit.SECONDS.toNanos(6);
                }
                if (worker == null || !worker.isAlive()) {
                    worker = startWorker();
                }
                return readWithWindowsHandle(worker, deadline);
            } finally {
                channel.unlock();
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IOException("Windows 凭据文件检查中断", interrupted);
        } finally {
            checks.release();
        }
    }

    private Process startWorker() throws IOException {
        ProcessBuilder command = new ProcessBuilder(executable, "-NoLogo", "-NoProfile",
                "-NonInteractive", "-EncodedCommand", helper);
        command.redirectError(ProcessBuilder.Redirect.DISCARD);
        Map<String, String> env = command.environment();
        env.keySet().removeIf(name -> !switch (name.toUpperCase(Locale.ROOT)) {
            case "SYSTEMROOT", "WINDIR", "TEMP", "TMP" -> true;
            default -> false;
        });
        env.put(DIRECTORY_ENV, directory.toString());
        env.put(FILE_ENV, file.toString());
        return command.start();
    }

    private byte[] readWithWindowsHandle(Process process, long deadline) throws IOException {
        // 超时后必须销毁整个管道。即使旧进程稍后写完，后续请求也只能使用全新的进程。
        // 定时器只操作这一次绑定的句柄，避免旧定时器结束下一次检查。
        AtomicBoolean pending = new AtomicBoolean(true);
        var timer = DEADLINES.schedule(() -> {
            if (pending.getAndSet(false)) {
                process.toHandle().destroyForcibly();
            }
        }, deadline - System.nanoTime(), TimeUnit.NANOSECONDS);
        byte[] payload = null;
        boolean complete = false;
        try {
            var command = process.getOutputStream();
            command.write(1);
            command.flush();
            var input = new DataInputStream(process.getInputStream());
            int size = input.readInt();
            if (size >= -67 && size <= -64) {
                throw new IOException("Windows 凭据文件检查失败，状态 " + -size);
            }
            if (size <= 0 || size > LIMIT) {
                throw new IOException("Windows 凭据文件检查响应无效");
            }
            payload = new byte[size];
            input.readFully(payload);
            if (!pending.getAndSet(false) || System.nanoTime() - deadline >= 0) {
                throw new IOException("Windows 凭据文件检查超时");
            }
            complete = true;
            return payload;
        } finally {
            pending.set(false);
            timer.cancel(false);
            if (!complete) {
                if (payload != null) {
                    Arrays.fill(payload, (byte) 0);
                }
                stopWorker();
            }
        }
    }

    private void stopWorker() {
        if (worker != null) {
            worker.destroyForcibly();
            worker = null;
        }
    }

    @Override
    public void close() {
        channel.lock();
        try {
            closed = true;
            stopWorker();
        } finally {
            channel.unlock();
        }
    }
}
