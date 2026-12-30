package com.industrialai.kb.knowledge.controller;

import java.util.UUID;
import java.util.concurrent.TimeUnit;

import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.event.Level;

/**
 * 输出业务决定和服务端生成的追踪号。
 *
 * <p>入口只接收枚举、追踪号与计时数据，避免把请求、上游应答或异常对象交给日志后端。
 */
final class KbAccessLog {

    private static final Logger LOGGER = LoggerFactory.getLogger(KbAccessLog.class);
    private static final String FORMAT = "service=kb-bff operation={} decision={} traceId={} elapsedMs={}";

    private KbAccessLog() {
    }

    static void success(KbOperation operation, UUID trace, long started) {
        record(Level.INFO, operation, "OK", trace, started);
    }

    static void rejected(KbOperation operation, KbFailure.Code code, UUID trace, long started) {
        record(Level.INFO, operation, code.name(), trace, started);
    }

    static void unexpected(KbOperation operation, UUID trace, long started) {
        record(Level.ERROR, operation, KbFailure.Code.INTERNAL_ERROR.name(), trace, started);
    }

    private static void record(Level level, KbOperation operation, String decision, UUID trace, long started) {
        LOGGER.atLevel(level).log(FORMAT, operation, decision, trace,
                TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started));
    }
}
