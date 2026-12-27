package com.industrialai.kb;

import static com.industrialai.kb.KbFailure.Code.CAPACITY_LIMIT;
import static com.industrialai.kb.KbFailure.Code.INTERNAL_ERROR;
import static com.industrialai.kb.KbFailure.Code.UPSTREAM_ERROR;
import static com.industrialai.kb.KbFailure.Code.UPSTREAM_TIMEOUT;
import static com.industrialai.kb.KbFailure.Code.UPSTREAM_UNAVAILABLE;

import java.io.IOException;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import com.fasterxml.jackson.databind.JsonNode;
import org.apache.hc.client5.http.classic.methods.HttpUriRequestBase;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.ClientProtocolException;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ClassicHttpResponse;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.Header;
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
final class PythonClient implements AutoCloseable {

    private static final String TRACE_HEADER = "X-Trace-Id";
    private static final int WORKERS = 8;
    private static final int MAX_RESPONSE_BYTES = 27 * 1024 * 1024;
    private final int port;
    private final CloseableHttpClient http;
    private final ThreadPoolExecutor workers = new ThreadPoolExecutor(WORKERS, WORKERS,
            0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(32));

    PythonClient(int port) {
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

    Object execute(KbOperation operation, BrowserRequest input, DevAccess.Identity identity, UUID trace) {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        HttpUriRequestBase request = new HttpUriRequestBase(operation.method, uri(operation, input));
        request.setHeader(HttpHeaders.AUTHORIZATION, "Bearer " + identity.delegationToken);
        request.setHeader(BrowserRequest.SUBJECT_HEADER, identity.subject.toString());
        request.setHeader(TRACE_HEADER, trace.toString());
        if (input.key() != null) {
            request.setHeader("Idempotency-Key", input.key().toString());
        }
        if (input.body() != null) {
            request.setEntity(new StringEntity(input.body().toString(), ContentType.APPLICATION_JSON));
        }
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

    private URI uri(KbOperation operation, BrowserRequest input) {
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

    private Object exchange(KbOperation operation, BrowserRequest input, UUID trace, HttpUriRequestBase request) {
        try {
            return http.execute(request, response -> {
                try {
                    return decode(operation, input, trace, response);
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

    private static Object decode(KbOperation operation, BrowserRequest input, UUID trace,
            ClassicHttpResponse response) throws IOException {
        Header[] echo = response.getHeaders(TRACE_HEADER);
        if (echo.length != 1 || !trace.toString().equals(echo[0].getValue()) || response.getEntity() == null) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        Header[] content = response.getHeaders(HttpHeaders.CONTENT_TYPE);
        if (content.length != 1) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        try {
            ContentType type = ContentType.parse(content[0].getValue());
            boolean problem = response.getCode() >= 400 && "application/problem+json".equalsIgnoreCase(type.getMimeType());
            if ((!"application/json".equalsIgnoreCase(type.getMimeType()) && !problem)
                    || (type.getCharset() != null && !StandardCharsets.UTF_8.equals(type.getCharset()))) {
                throw new KbFailure(UPSTREAM_ERROR);
            }
        } catch (IllegalArgumentException invalidType) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        try {
            JsonNode body = ProtocolJson.read(response.getEntity().getContent(), MAX_RESPONSE_BYTES);
            if (response.getCode() == operation.successStatus) {
                return UpstreamData.verify(operation, input, body);
            }
            throw translate(operation, response, body, trace);
        } catch (SocketTimeoutException timeout) {
            throw timeout;
        } catch (IOException invalidBody) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
    }

    private static KbFailure translate(KbOperation operation, ClassicHttpResponse response, JsonNode body, UUID trace) {
        JsonNode code = body.path("code");
        JsonNode details = body.path("details");
        if (!code.isTextual() || !body.path("message").isTextual() || !body.path("retryable").isBoolean()
                || !details.isArray() || !details.isEmpty() || !trace.toString().equals(body.path("trace_id").textValue())) {
            return new KbFailure(UPSTREAM_ERROR);
        }
        int status = response.getCode();
        if (status == 503 || (status == 401 && code.textValue().equals("INTERNAL_AUTH_FAILED"))) {
            return new KbFailure(UPSTREAM_UNAVAILABLE);
        }
        KbFailure.Code mapped = KbFailure.Code.fromUpstream(status, code.textValue());
        mapped = switch (mapped) {
            case REVISION_CONFLICT -> operation == KbOperation.SAVE_SETTINGS ? mapped : UPSTREAM_ERROR;
            case IDEMPOTENCY_CONFLICT, REQUEST_IN_PROGRESS -> operation.idempotentKeyRequired ? mapped : UPSTREAM_ERROR;
            default -> mapped;
        };
        if (mapped == CAPACITY_LIMIT) {
            Header[] after = response.getHeaders(HttpHeaders.RETRY_AFTER);
            if (after.length > 1 || (after.length == 1 && !after[0].getValue().matches("[0-9]{1,10}"))) {
                return new KbFailure(UPSTREAM_ERROR);
            }
            return new KbFailure(mapped, after.length == 1 ? after[0].getValue() : null);
        }
        return new KbFailure(mapped);
    }

    @Override
    public void close() throws IOException {
        workers.shutdownNow();
        http.close();
    }
}
