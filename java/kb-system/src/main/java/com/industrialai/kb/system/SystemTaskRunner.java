package com.industrialai.kb.system;

import java.time.Instant;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * 与本机管理实例同生命周期的单线程调度器。所有计算均在管理事务内完成，
 * 进程中断后由最后一次成功提交的任务状态继续，执行逻辑没有实例外的副作用。
 */
public final class SystemTaskRunner implements AutoCloseable {

    private static final Logger LOG = LoggerFactory.getLogger(SystemTaskRunner.class);
    private final SystemService service;
    private final ScheduledExecutorService timer = Executors.newSingleThreadScheduledExecutor(action -> {
        Thread thread = new Thread(action, "kb-local-tasks");
        thread.setDaemon(true);
        return thread;
    });
    private boolean unavailable;

    public SystemTaskRunner(SystemService service) {
        this.service = service;
        timer.scheduleWithFixedDelay(this::poll, 1, 1, TimeUnit.SECONDS);
    }

    private void poll() {
        try {
            synchronized (service) {
                if (timer.isShutdown()) {
                    return;
                }
                service.tick(Instant.now());
            }
            if (unavailable) {
                LOG.info("本机调度检查已恢复");
                unavailable = false;
            }
        } catch (RuntimeException failure) {
            // 定时线程抛出的异常会中止后续轮询。失败时保留原快照，下轮从原进度重试。
            if (!unavailable) {
                LOG.warn("本机任务进度未能提交，请检查管理存储状态");
                unavailable = true;
            }
        }
    }

    @Override
    public void close() {
        // 先让正在提交的原子替换结束，避免停服时中断 FileChannel，随后才释放存储锁。
        synchronized (service) {
            timer.shutdown();
        }
    }
}
