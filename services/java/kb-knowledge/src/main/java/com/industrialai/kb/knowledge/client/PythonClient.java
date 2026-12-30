package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.exception.KbFailure.Code.CAPACITY_LIMIT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.INTERNAL_ERROR;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_ERROR;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_TIMEOUT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_UNAVAILABLE;

import java.io.IOException;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import org.apache.hc.client5.http.ClientProtocolException;
import org.apache.hc.client5.http.classic.methods.HttpUriRequestBase;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.HttpHeaders;
import org.apache.hc.core5.http.io.entity.StringEntity;
import org.apache.hc.core5.net.URIBuilder;
import org.apache.hc.core5.util.Timeout;

/**
 * 在固定环回地址调用 Python 业务接口。
 *
 * <p>仅构造白名单头，禁止跳转、缓存 Cookie 和自动重试。连接上限 1 秒，
 * 包含排队、连接与读完整响应的总预算为 5 秒，超时取消正在执行的请求。
 * <p>每次成功响应在返回前校验追踪和数据形状，错误正文只用于查表。
 */
public final class PythonClient implements AutoCloseable {

    static final String TRACE_HEADER = "X-Trace-Id";
    private static final int WORKERS = 8;
    private final int port;
    private final CloseableHttpClient http;
    private final ThreadPoolExecutor workers = new ThreadPoolExecutor(WORKERS, WORKERS,
            0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(32));

    public PythonClient(int port) {
        this.port = port;
        var connections = PoolingHttpClientConnectionManagerBuilder.create()
                .setDefaultConnectionConfig(ConnectionConfig.custom()
                        .setConnectTimeout(Timeout.ofSeconds(1)).setSocketTimeout(Timeout.ofSeconds(5)).build())
                .setMaxConnTotal(WORKERS).setMaxConnPerRoute(WORKERS).build();
        http = HttpClients.custom().setConnectionManager(connections)
                .setDefaultRequestConfig(RequestConfig.custom()
                        .setConnectionRequestTimeout(Timeout.ofSeconds(1))
                        .setResponseTimeout(Timeout.ofSeconds(5)).build())
                .disableAutomaticRetries().disableRedirectHandling().disableCookieManagement()
                .disableContentCompression().disableAuthCaching().disableDefaultUserAgent().build();
    }

    public Object execute(KbOperation operation, KbRequest input, DevAccess.Identity identity, UUID trace) {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        HttpUriRequestBase request = new HttpUriRequestBase(operation.method, uri(operation, input));
        request.setHeader(HttpHeaders.AUTHORIZATION, "Bearer " + identity.delegationToken());
        request.setHeader(KbRequest.SUBJECT_HEADER, identity.subject().toString());
        request.setHeader(TRACE_HEADER, trace.toString());
        if (input.key() != null) {
            request.setHeader("Idempotency-Key", input.key().toString());
        }
        if (input.body() != null) {
            request.setEntity(new StringEntity(input.body().toString(), ContentType.APPLICATION_JSON));
        }
        // 线程池和等待队列均有上限。排队也消耗本次调用预算，超时后禁止在此跳自动重发。
        Future<Object> call;
        try {
            call = workers.submit(() -> exchange(operation, input, trace, request));
        } catch (RejectedExecutionException busy) {
            throw new KbFailure(operation.method.equals("GET") ? UPSTREAM_UNAVAILABLE : CAPACITY_LIMIT,
                    operation.method.equals("GET") ? null : "1");
        }
        try {
            return call.get(Math.max(0, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
        } catch (TimeoutException timeout) {
            cancel(request, call);
            throw new KbFailure(UPSTREAM_TIMEOUT);
        } catch (InterruptedException interrupted) {
            cancel(request, call);
            Thread.currentThread().interrupt();
            throw new KbFailure(UPSTREAM_UNAVAILABLE);
        } catch (ExecutionException failed) {
            if (failed.getCause() instanceof KbFailure failure) {
                throw failure;
            }
            throw new KbFailure(INTERNAL_ERROR);
        }
    }

    private void cancel(HttpUriRequestBase request, Future<Object> call) {
        request.cancel();
        call.cancel(true);
        workers.purge();
    }

    private URI uri(KbOperation operation, KbRequest input) {
        URIBuilder uri = new URIBuilder().setScheme("http").setHost("127.0.0.1").setPort(port)
                .setPath(operation.upstreamPath(input.kbId(), input.sessionId()));
        if (operation.paged) {
            if (input.cursor() != null) {
                uri.addParameter("cursor", input.cursor());
            }
            uri.addParameter("limit", String.valueOf(input.limit()));
        }
        try {
            return uri.build();
        } catch (URISyntaxException invalid) {
            throw new KbFailure(INTERNAL_ERROR);
        }
    }

    private Object exchange(KbOperation operation, KbRequest input, UUID trace, HttpUriRequestBase request) {
        try {
            return http.execute(request, response -> {
                try {
                    return PythonResponseDecoder.decode(operation, input, trace, response);
                } catch (IOException | RuntimeException failed) {
                    /*
                     * 保留已判定的响应错误，避免 HttpClient 在关闭时继续读取未完成的响应体。
                     * 解析阶段由响应处理器持有流，先中止尚未回收的连接，再由库关闭响应。
                     * 已读到 EOF 的连接已交还连接池，不受此请求的取消影响。
                     */
                    request.cancel();
                    throw failed;
                }
            });
        } catch (SocketTimeoutException timeout) {
            throw new KbFailure(UPSTREAM_TIMEOUT);
        } catch (ClientProtocolException invalidResponse) {
            throw new KbFailure(UPSTREAM_ERROR);
        } catch (IOException unavailable) {
            throw new KbFailure(UPSTREAM_UNAVAILABLE);
        }
    }

    @Override
    public void close() throws IOException {
        workers.shutdownNow();
        http.close();
    }
}
