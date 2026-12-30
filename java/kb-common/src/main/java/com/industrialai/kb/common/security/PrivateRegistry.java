package com.industrialai.kb.common.security;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.Base64;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;

/**
 * 限定本机 Windows 凭据文件的位置，并通过已校验的文件句柄读取。
 *
 * <p>JDK 文件存储类型不能区分映射网络盘。本机 Windows 助手在读取前核对实际卷、
 * 路径各级重解析属性及实际句柄的 DACL；凭据仅通过私有子进程管道返回。
 * <p>助手不可用、超时或元数据不明均失败关闭。
 */
final class PrivateRegistry {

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
    private final Semaphore checks = new Semaphore(8);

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
            return readWithWindowsHandle();
        } finally {
            checks.release();
        }
    }

    private byte[] readWithWindowsHandle() throws IOException {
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
        Process process = command.start();
        var completed = process.onExit().orTimeout(2, TimeUnit.SECONDS);
        completed.exceptionally(timeout -> {
            process.destroyForcibly();
            return process;
        });
        try (InputStream output = process.getInputStream()) {
            byte[] payload = output.readNBytes(LIMIT + 1);
            int status = completed.get().exitValue();
            if (status != 0 || payload.length == 0 || payload.length > LIMIT) {
                throw new IOException("Windows 凭据文件检查失败，状态 " + status);
            }
            return payload;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IOException("Windows 凭据文件检查中断", interrupted);
        } catch (ExecutionException timeout) {
            throw new IOException("Windows 凭据文件检查未完成", timeout);
        } finally {
            if (process.isAlive()) {
                process.destroyForcibly();
            }
        }
    }
}
