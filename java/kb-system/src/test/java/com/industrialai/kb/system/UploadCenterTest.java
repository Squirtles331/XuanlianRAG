package com.industrialai.kb.system;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.Base64;
import java.util.EnumSet;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageOutputStream;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.UploadCenter.Progress;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** 使用真实存储、虚构主体与定长合成字节，逐次核对错误路径不改变磁盘事实。 */
class UploadCenterTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final UUID OWNER = UUID.randomUUID();
    private static final Instant START = Instant.parse("2026-12-30T00:00:00Z");
    private static final Clock CLOCK = Clock.fixed(START, ZoneOffset.UTC);
    private static final int PART = UploadCenter.PART_SIZE;
    private static final JsonNode COMPLETE = JSON.createObjectNode().put("action", "complete");
    private static final byte[] BYTES = new byte[PART + 2];
    private final UploadCenter uploads = new UploadCenter(CLOCK);
    private SystemService service;
    private LocalSystemStore store;
    private String secret;

    @BeforeEach
    void start(@TempDir Path temporary) throws IOException {
        Path directory = Files.createDirectory(temporary.resolve("private"));
        var acl = Files.getFileAttributeView(directory, AclFileAttributeView.class);
        acl.setAcl(List.of(AclEntry.newBuilder().setPrincipal(acl.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class)).setFlags(FILE_INHERIT, DIRECTORY_INHERIT)
                .build()));
        Path registry = Files.writeString(directory.resolve("registry.json"), "fixture");
        store = new LocalSystemStore(directory, registry);
        service = new SystemService(store, OWNER, CLOCK);
        secret = login(OWNER);
    }

    @AfterEach
    void stop() {
        if (store != null) {
            store.close();
        }
    }

    @Test
    void outOfOrderAndRetryCommitExactlyOneFileAndOneRevision() {
        byte[] bytes = BYTES.clone();
        bytes[0] = 8;
        bytes[PART] = 26;
        var request = create("示例.bin", bytes);
        byte[] snapshot = store.read();
        var start = begin(request);
        assertThat(start.totalParts()).isEqualTo(2);
        assertThat(start.expiresAt()).isEqualTo(START.plusSeconds(900).toString());
        var id = start.id();
        var tail = part(1, bytes);
        var progress = (Progress) put(id, tail);
        assertThat(progress.receivedBytes()).isEqualTo(2);
        assertThat(progress.received()).containsExactly(1);
        assertThat(put(id, tail)).isEqualTo(progress);
        assertThat(begin(request)).isEqualTo(progress);
        assertThat(execute("GET", id, null)).isEqualTo(progress);
        reject(409, () -> put(id, part(1, BYTES)));
        reject(409, () -> put(id, COMPLETE));
        assertThat(((Progress) put(id, part(0, bytes))).receivedBytes()).isEqualTo(bytes.length);
        assertThat(Arrays.equals(store.read(), snapshot)).isTrue();
        var saved = ((SystemService.Change) put(id, COMPLETE)).view();
        assertThat(saved.revision()).isEqualTo(2);
        assertThat(saved.files().fileCount()).isOne();
        assertThat(saved.files().usedBytes()).isEqualTo(bytes.length);
        var download = service.download(OWNER, saved.files().items().get(0).id());
        assertThat(Base64.getDecoder().decode(download.content())).isEqualTo(bytes);
        reject(404, () -> put(id, COMPLETE));
        reject(409, () -> begin(request));
    }

    @Test
    void rejectsInvalidLengthIndexDigestAndNonCanonicalBase64() {
        for (var invalid : List.of(create("a", BYTES).put("size", -1), create("a", BYTES).put("size", 327681),
                create("a", BYTES).put("size", "12290"), create("a", BYTES).put("unexpected", false),
                create("a", BYTES).put("sha256", "missing"), create("../data", BYTES))) {
            reject(422, () -> begin(invalid));
        }
        reject(404, () -> begin(create("a", BYTES).put("parentId", "missing")));
        String id = begin(create("a", BYTES).put("sha256", "0".repeat(64))).id();
        for (var invalid : List.of(part(1, BYTES).put("index", -1), part(1, BYTES).put("index", 2),
                part(1, BYTES).put("content", "AAA"), part(1, BYTES).put("content", "AAE!"),
                part(1, BYTES).put("content", "AAB="), part(1, BYTES).put("content", "AAAA"),
                part(1, BYTES).put("extra", true), part(1, BYTES).put("action", "complete"))) {
            reject(422, () -> put(id, invalid));
        }
        put(id, part(0, BYTES));
        put(id, part(1, BYTES));
        reject(422, () -> put(id, COMPLETE));
        reject(404, () -> execute("GET", id, null));
        assertThat(service.read(OWNER).files().items()).isEmpty();
    }

    @Test
    void isolatedBySubjectAndSessionAndInvalidAfterLogout() {
        UUID member = UUID.randomUUID();
        service.change(OWNER, 1, "POST", "users", null,
                JSON.valueToTree(new SystemState.User(member.toString(), "成员", "", List.of(), true)));
        String memberSecret = login(member);
        String other = login(OWNER);
        String id = begin(create("file", BYTES)).id();
        reject(404, () -> uploads.execute(service, member, memberSecret, 0, "GET", id, null));
        reject(401, () -> uploads.execute(service, OWNER, memberSecret, 0, "GET", id, null));
        reject(404, () -> uploads.execute(service, OWNER, other, 2, "PUT", id, part(0, BYTES)));
        reject(404, () -> uploads.execute(service, OWNER, other, 2, "DELETE", id, null));
        service.monitor(OWNER).logout(OWNER.toString(), secret);
        reject(401, () -> execute("GET", id, null));
        assertThat(service.read(OWNER).files().items()).isEmpty();
    }

    @Test
    void removingTenantFileAccessStopsAnInFlightTransfer() {
        UUID tenant = UUID.randomUUID();
        service.change(OWNER, 1, "POST", "plans", null,
                JSON.valueToTree(new TenantCenter.Plan("team", "协作", List.of("files"), 2, true, "")));
        service.change(OWNER, 2, "POST", "tenants", null,
                JSON.valueToTree(new TenantCenter.Tenant("east", "东区", tenant.toString(), "team",
                        "", "", START.plusSeconds(3600).toString(), true)));
        String key = login(tenant);
        var progress = (Progress) uploads.execute(service, tenant, key, 1, "POST", null, create("a", BYTES));
        reject(404, () -> execute("GET", progress.id(), null));
        service.change(OWNER, 3, "PUT", "plans", "team",
                JSON.valueToTree(new TenantCenter.Plan("team", "协作", List.of("settings"), 2, true, "")));
        reject(403, () -> uploads.execute(service, tenant, key, 0, "GET", progress.id(), null));
        reject(403, () -> uploads.execute(service, tenant, key, 1, "PUT", progress.id(), part(0, BYTES)));
        reject(403, () -> uploads.execute(service, tenant, key, 2, "PUT", progress.id(), COMPLETE));
    }

    @Test
    void currentRevisionAndLiveStoragePolicyApplyToCompletion() {
        String id = begin(create("file", BYTES)).id();
        put(id, part(0, BYTES));
        put(id, part(1, BYTES));
        storage(false, 100);
        reject(412, () -> uploads.execute(service, OWNER, secret, 1, "PUT", id, COMPLETE));
        reject(409, () -> put(id, COMPLETE));
        storage(true, 1);
        reject(422, () -> put(id, COMPLETE));
        storage(true, 100);
        assertThat(((SystemService.Change) put(id, COMPLETE)).view().files().fileCount()).isOne();
    }

    @Test
    void cancelAndAbsoluteExpiryReclaimPerUserSlots() {
        String id = begin(create("a", BYTES)).id();
        String second = begin(create("b", BYTES)).id();
        reject(429, () -> begin(create("c", BYTES)));
        put(id, part(0, BYTES));
        execute("DELETE", id, null);
        reject(404, () -> execute("GET", id, null));
        String replacement = begin(create("c", BYTES)).id();
        uploads.evict(START.plusSeconds(899));
        assertThat(execute("GET", second, null)).isInstanceOf(Progress.class);
        uploads.evict(START.plusSeconds(900));
        reject(404, () -> execute("GET", second, null));
        reject(404, () -> execute("GET", replacement, null));
        assertThat(service.read(OWNER).revision()).isOne();
    }

    @Test
    void temporaryBytesAreBoundedAcrossUsersBeforeAnyPartsArrive() {
        byte[] large = new byte[320 * 1024];
        for (int i = 0; i < 4; i++) {
            UUID member = UUID.randomUUID();
            service.change(OWNER, service.read(OWNER).revision(), "POST", "users", null,
                    JSON.valueToTree(new SystemState.User(member.toString(), "成员" + i, "", List.of(), true)));
            String key = login(member);
            int revision = service.read(member).revision();
            if (i < 3) {
                uploads.execute(service, member, key, revision, "POST", null, create("a", large));
                uploads.execute(service, member, key, revision, "POST", null, create("b", large));
            } else {
                reject(429, () -> uploads.execute(service, member, key, revision, "POST", null, create("a", large)));
                uploads.execute(service, member, key, revision, "POST", null, create("a", BYTES));
            }
        }
    }

    @Test
    void previewRequiresRealBoundedJpegOrStrictPcmWave() throws IOException {
        var output = new ByteArrayOutputStream();
        try (var stream = new MemoryCacheImageOutputStream(output)) {
            assertThat(ImageIO.write(new BufferedImage(2, 2, BufferedImage.TYPE_INT_RGB), "jpeg", stream)).isTrue();
        }
        byte[] wave = ByteBuffer.allocate(48).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(0x46464952).putInt(40).putInt(0x45564157).putInt(0x20746D66).putInt(16)
                .putShort((short) 1).putShort((short) 1).putInt(8000).putInt(16000)
                .putShort((short) 2).putShort((short) 16).putInt(0x61746164).putInt(4).putInt(0).array();
        assertThat(preview("a.jpg", output.toByteArray())).isEqualTo("jpeg");
        assertThat(preview("b.jpeg", wave)).isEqualTo("none");
        assertThat(preview("a.wav", wave)).isEqualTo("wav");
        wave[40] = 7;
        assertThat(preview("b.wav", wave)).isEqualTo("none");
    }

    @Test
    void offersLocalPdfRendererOnlyForPdfEnvelopeAndSuffix() {
        var payload = "%PDF-1.7\nstartxref\n10\n%%EOF\r\n";
        assertThat(preview("a.PDF", payload.getBytes(StandardCharsets.US_ASCII))).isEqualTo("pdf");
        assertThat(preview("bad.pdf", (payload + "html").getBytes(StandardCharsets.US_ASCII))).isEqualTo("none");
        assertThat(preview("file.pdf", "plain text".getBytes(StandardCharsets.US_ASCII))).isEqualTo("none");
        assertThat(preview("file.bin", payload.getBytes(StandardCharsets.US_ASCII))).isEqualTo("none");
    }

    private String preview(String name, byte[] bytes) {
        String id = begin(create(name, bytes)).id();
        put(id, part(0, bytes));
        var saved = ((SystemService.Change) put(id, COMPLETE)).view();
        String file = saved.files().items().stream().filter(row -> row.name().equals(name)).findFirst().orElseThrow().id();
        return service.download(OWNER, file).preview();
    }

    @Test
    void mp4RequiresAContainedVideoTrackAndBoundedBoxes() {
        var file = ByteBuffer.allocate(116);
        file.putInt(16).put("ftypisom".getBytes(StandardCharsets.US_ASCII)).putInt(0);
        file.putInt(12).put("mdat".getBytes(StandardCharsets.US_ASCII)).putInt(0);
        file.putInt(88).put("moov".getBytes(StandardCharsets.US_ASCII));
        file.putInt(80).put("trak".getBytes(StandardCharsets.US_ASCII));
        file.putInt(72).put("mdia".getBytes(StandardCharsets.US_ASCII));
        file.putInt(20).put("hdlr".getBytes(StandardCharsets.US_ASCII)).putLong(0).put("vide".getBytes(StandardCharsets.US_ASCII));
        file.putInt(44).put("minf".getBytes(StandardCharsets.US_ASCII));
        file.putInt(36).put("dinf".getBytes(StandardCharsets.US_ASCII));
        file.putInt(28).put("dref".getBytes(StandardCharsets.US_ASCII)).putInt(0).putInt(1);
        file.putInt(12).put("url ".getBytes(StandardCharsets.US_ASCII)).putInt(1);
        assertThat(preview("local.mp4", file.array())).isEqualTo("mp4");
        file.putInt(112, 0);
        assertThat(preview("remote.mp4", file.array())).isEqualTo("none");
        file.putInt(0, Integer.MAX_VALUE);
        assertThat(preview("malformed.mp4", file.array())).isEqualTo("none");
    }

    private void storage(boolean enabled, int max) {
        service.change(OWNER, service.read(OWNER).revision(), "PUT", "storage", null,
                JSON.valueToTree(new SystemState.Storage(enabled, max, 512)));
    }

    private String login(UUID subject) {
        return service.monitor(subject).login(subject.toString(), service.read(subject).displayName());
    }

    private Progress begin(ObjectNode input) {
        return (Progress) execute("POST", null, input);
    }

    private Object put(String id, JsonNode input) {
        return execute("PUT", id, input);
    }

    private Object execute(String method, String id, JsonNode input) {
        return uploads.execute(service, OWNER, secret, service.read(OWNER).revision(), method, id, input);
    }

    private static ObjectNode create(String name, byte[] bytes) {
        try {
            String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
            return JSON.createObjectNode().put("parentId", "").put("name", name)
                    .put("size", bytes.length).put("sha256", digest);
        } catch (NoSuchAlgorithmException unavailable) {
            throw new AssertionError(unavailable);
        }
    }

    private static ObjectNode part(int index, byte[] bytes) {
        byte[] slice = Arrays.copyOfRange(bytes, index * PART, Math.min(bytes.length, (index + 1) * PART));
        return JSON.createObjectNode().put("action", "part").put("index", index)
                .put("content", Base64.getEncoder().encodeToString(slice));
    }

    private void reject(int status, ThrowingCallable action) {
        byte[] snapshot = store.read();
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
        assertThat(Arrays.equals(store.read(), snapshot)).isTrue();
    }
}
