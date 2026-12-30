package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Instant;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.IntStream;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;

/**
 * 管理台单实例的分片暂存。所有调用和定时清理都由 SystemService 的事务锁串行化。
 * 上传只占用有界内存，只有所有分片、总长度和文件摘要一致后才会写入私有文件快照。
 */
final class UploadCenter {
    static final int PART_SIZE = 12 * 1024;
    private static final int MAX_SESSIONS = 16;
    private static final int MAX_BYTES = 2 * 1024 * 1024;
    private static final int MAX_PER_USER = 2;
    private static final int LIFETIME_SECONDS = 900;
    private final Map<String, Transfer> transfers = new HashMap<>();
    private final Clock clock;

    UploadCenter() {
        this(Clock.systemUTC());
    }

    UploadCenter(Clock clock) {
        this.clock = clock;
    }

    record Progress(String id, int partSize, int totalParts, List<Integer> received, int receivedBytes,
            String expiresAt) {
    }

    private record Owner(UUID subject, String tenant, String session) {
    }

    private record Start(String parentId, String name, int size, String sha256) {
        @Override
        public String toString() {
            return "Start[redacted]";
        }
    }

    private record Part(String action, int index, String content) {
        @Override
        public String toString() {
            return "Part[redacted]";
        }
    }

    /** 外层入口已校验凭据和客户端。每次仍检查实时套餐、会话、存储策略及当前快照版本。 */
    Object execute(SystemService service, UUID actor, String secret, int expected, String method, String id,
            JsonNode input) {
        synchronized (service) {
            Instant now = clock.instant();
            evict(now);
            var view = service.read(actor);
            if (view.files() == null) {
                throw SystemFailure.denied();
            }
            // 只绑定会话公开编号，不在暂存区保留任何原始令牌。
            String session = service.monitor(actor).sessionId(actor.toString(), secret);
            var owner = new Owner(actor, view.tenant() == null ? "" : view.tenant().id(), session);
            if (!method.equals("GET") && view.revision() != expected) {
                throw new SystemFailure(412, "REVISION_CONFLICT", "数据已更新，请刷新后重新核对");
            }
            if (method.equals("POST") && id == null) {
                return start(owner, SystemService.parse(input, Start.class), view.files(), now);
            }
            var transfer = transfers.get(id);
            if (transfer == null || !transfer.owner.equals(owner)) {
                throw missing();
            }
            if (method.equals("DELETE") && input == null) {
                discard(transfer);
                return Map.of("cancelled", true);
            }
            var file = transfer.file;
            FileCenter.checkUpload(view.files(), file.parentId(), file.name(), file.size());
            if (method.equals("GET") && input == null) {
                return transfer.progress();
            }
            if (!method.equals("PUT") || input == null) {
                throw missing();
            }
            if ("part".equals(input.path("action").asText())) {
                return transfer.accept(SystemService.parse(input, Part.class));
            }
            if (!"complete".equals(input.path("action").asText()) || input.size() != 1) {
                throw invalid("分片操作无效");
            }
            if (transfer.receivedBytes != file.size()) {
                throw conflict("分片尚未传齐，请先继续上传");
            }
            if (!file.sha256().equals(sha256(transfer.bytes))) {
                discard(transfer);
                throw invalid("文件校验失败，已清除暂存，请重新上传");
            }
            // 提交仍由原始文件创建路径统一校验与原子写入，临时片不改变配置版本。
            // 如果提交失败，保留未过期的分片，用户刷新确认状态后可以重试。
            var create = JsonNodeFactory.instance.objectNode().put("parentId", file.parentId())
                    .put("name", file.name()).put("folder", false)
                    .put("content", Base64.getEncoder().encodeToString(transfer.bytes));
            var result = service.commit(actor, expected, "POST", "files", null, create);
            discard(transfer);
            return result;
        }
    }

    private Progress start(Owner owner, Start file, FileCenter.View view, Instant now) {
        FileCenter.checkUpload(view, file.parentId(), file.name(), file.size());
        if (!file.sha256().matches("[0-9a-f]{64}")) {
            throw invalid("请提供文件的 SHA-256 校验值");
        }
        int occupied = 0;
        int count = 0;
        for (var transfer : transfers.values()) {
            // 初始化响应丢失时，重选同一份文件可找回当前会话的已收分片，不能按名称混传。
            if (transfer.owner.equals(owner) && transfer.file.equals(file)) {
                return transfer.progress();
            }
            if (transfer.owner.subject().equals(owner.subject())) {
                count++;
            }
            occupied += transfer.file.size();
        }
        if (count >= MAX_PER_USER || transfers.size() >= MAX_SESSIONS || occupied + file.size() > MAX_BYTES) {
            throw new SystemFailure(429, "CAPACITY_LIMIT", "暂存空间已满，请先完成或取消上传，或稍后重试");
        }
        var transfer = new Transfer(owner, file, now.plusSeconds(LIFETIME_SECONDS));
        transfers.put(transfer.id, transfer);
        return transfer.progress();
    }

    void evict(Instant now) {
        transfers.values().removeIf(transfer -> {
            if (now.isBefore(transfer.expiresAt)) {
                return false;
            }
            Arrays.fill(transfer.bytes, (byte) 0);
            return true;
        });
    }

    private void discard(Transfer transfer) {
        transfers.remove(transfer.id);
        Arrays.fill(transfer.bytes, (byte) 0);
    }

    private static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException("文件校验不可用");
        }
    }

    private static final class Transfer {
        private final String id = UUID.randomUUID().toString();
        private final Owner owner;
        private final Start file;
        private final Instant expiresAt;
        private final byte[] bytes;
        private final boolean[] received;
        private int receivedBytes;

        private Transfer(Owner owner, Start file, Instant expiresAt) {
            this.owner = owner;
            this.file = file;
            this.expiresAt = expiresAt;
            this.bytes = new byte[file.size()];
            this.received = new boolean[(file.size() + PART_SIZE - 1) / PART_SIZE];
        }

        private Progress progress() {
            var indexes = IntStream.range(0, received.length).filter(i -> received[i]).boxed().toList();
            return new Progress(id, PART_SIZE, received.length, indexes, receivedBytes, expiresAt.toString());
        }

        private Progress accept(Part part) {
            int index = part.index();
            if (index < 0 || index >= received.length) {
                throw invalid("分片序号超出范围");
            }
            int offset = index * PART_SIZE;
            int length = Math.min(PART_SIZE, bytes.length - offset);
            if (part.content().length() != (length + 2) / 3 * 4) {
                throw invalid("分片长度不符");
            }
            byte[] decoded;
            try {
                decoded = Base64.getDecoder().decode(part.content());
            } catch (IllegalArgumentException malformed) {
                throw invalid("分片编码无效");
            }
            if (decoded.length != length || !Base64.getEncoder().encodeToString(decoded).equals(part.content())) {
                throw invalid("分片长度或编码无效");
            }
            // 只接受与既有内容相同的重传，避免重复计量和分片静默替换。
            if (received[index]) {
                if (!Arrays.equals(bytes, offset, offset + length, decoded, 0, length)) {
                    throw conflict("此分片已收到且内容不同，请取消后重新上传");
                }
            } else {
                System.arraycopy(decoded, 0, bytes, offset, length);
                received[index] = true;
                receivedBytes += length;
            }
            return progress();
        }
    }
}
