package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.UUID;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageOutputStream;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.FileCenter.Item;
import com.industrialai.kb.system.FileCenter.Node;
import com.industrialai.kb.system.FileCenter.State;
import com.industrialai.kb.system.SystemState.Storage;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/**
 * 检查真实字节的保存与读取，以及快照恢复、私有目录、回收组和容量约束。
 *
 * <p>文件内容全部由测试生成。图片使用内存流创建，不依赖用户目录或外部数据。
 */
class FileCenterTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Instant NOW = Instant.parse("2026-12-30T10:00:00Z");
    private static final String OWNER = UUID.randomUUID().toString();
    private static final String SECOND = UUID.randomUUID().toString();
    private static final String THIRD = UUID.randomUUID().toString();
    private static final byte[] TEXT = "合成资料 <b>纯文本</b>".getBytes(StandardCharsets.UTF_8);
    private SystemState system = SystemState.initial(OWNER);
    private State state = FileCenter.initial();

    @Test
    void keepsPrivateBytesOutOfTheListAndRejectsCrossOwnerReferences() {
        configure(SystemState.DEFAULT_STORAGE);
        String parent = create(SECOND, "", "目录", null);
        String child = create(SECOND, parent, "资料.txt", TEXT);
        var mine = view(SECOND);
        assertThat(mine.fileCount()).isOne();
        assertThat(mine.folderCount()).isOne();
        assertThat(mine.usedBytes()).isEqualTo(TEXT.length);
        assertThat(mine.items()).extracting(Item::size).containsExactly(TEXT.length, TEXT.length);
        assertThat(JSON.valueToTree(mine).toString()).doesNotContain(SECOND, "content", encoded(TEXT));
        assertThat(view(OWNER).items()).isEmpty();
        assertThat(view(OWNER).usedBytes()).isZero();
        rejects(404, () -> FileCenter.download(state, OWNER, child));
        rejects(404, () -> FileCenter.download(state, SECOND, parent));
        rejects(404, () -> create(OWNER, parent, "错误目录.txt", TEXT));
        rejects(404, () -> delete(child));
        rejects(404, () -> put(child, "rename", "新名称"));
        rejects(409, () -> FileCenter.removeUser(state, SECOND));
        assertThat(FileCenter.removeUser(state, THIRD)).isEqualTo(state);
        var restored = SystemService.parse(JSON.valueToTree(state), State.class);
        FileCenter.validate(restored, system);
        var reply = FileCenter.download(restored, SECOND, child);
        assertThat(Base64.getDecoder().decode(reply.content())).isEqualTo(TEXT);
        assertThat(reply.preview()).isEqualTo("text");
        assertThat(reply.toString()).doesNotContain(encoded(TEXT));
    }

    @Test
    void restoresRecursiveGroupsAndKeepsSeparatelyTrashedFilesIndependent() {
        String root = create(OWNER, "", "笔记", null);
        String parent = create(OWNER, root, "草稿", null);
        String first = create(OWNER, parent, "甲.txt", TEXT);
        String second = create(OWNER, parent, "乙.txt", TEXT);
        delete(first);
        delete(root);
        assertThat(view(OWNER).usedBytes()).isEqualTo(2 * TEXT.length);
        assertThat(view(OWNER).trashCount()).isEqualTo(2);
        assertThat(view(OWNER).items()).extracting(Item::id).containsExactly(root, first);
        assertThat(view(OWNER).items()).extracting(Item::size).containsExactly(TEXT.length, TEXT.length);
        rejects(409, () -> FileCenter.removeUser(state, OWNER));
        rejects(404, () -> FileCenter.download(state, OWNER, second));
        rejects(422, () -> put(second, "restore", null));
        rejects(422, () -> put(second, "purge", "乙.txt"));
        put(root, "restore", null);
        assertThat(FileCenter.download(state, OWNER, second).content()).isEqualTo(encoded(TEXT));
        rejects(404, () -> FileCenter.download(state, OWNER, first));
        delete(root);
        rejects(422, () -> put(root, "purge", "错误名称"));
        put(root, "purge", "笔记");
        put(first, "restore", null);
        assertThat(view(OWNER).items()).singleElement().satisfies(file -> {
            assertThat(file.parentId()).isEmpty();
            assertThat(file.name()).isEqualTo("甲.txt");
        });
    }

    @Test
    void conflictingRestoreRequiresExplicitRenameBeforeRetry() {
        String id = create(OWNER, "", "Demo.txt", TEXT);
        rejects(409, () -> create(OWNER, "", "ＤＥＭＯ.txt", null));
        delete(id);
        String newer = create(OWNER, "", "demo.TXT", TEXT);
        rejects(409, () -> put(id, "restore", null));
        put(newer, "rename", "保留.txt");
        put(id, "restore", null);
        assertThat(view(OWNER).items()).extracting(Item::name).containsExactly("Demo.txt", "保留.txt");
    }

    @ParameterizedTest
    @ValueSource(strings = {"", " .", "..", "../资料", "目录\\资料", "C:名称", "CON.txt", "LPT¹", "尾部.",
            "a\u202Eb", "a\nb", "a\u0000b", "a／b", "<script>", "a*"})
    void refusesPathsAndMisleadingNames(String name) {
        rejects(422, () -> create(OWNER, "", name, TEXT));
        assertThat(state.items()).isEmpty();
    }

    @Test
    void requiresCanonicalContentAndExactFieldTypes() {
        for (var input : List.of(upload("", "a.txt", TEXT).put("owner", SECOND),
                upload("", "a.txt", TEXT).put("folder", "false"),
                upload("", "a.txt", TEXT).put("folder", true),
                upload("", "a.txt", null).put("folder", false),
                upload("", "a.txt", TEXT).put("content", "YQ"),
                upload("", "a.txt", TEXT).put("content", "AB=="),
                upload("", "a.txt", TEXT).put("content", "***"))) {
            rejects(422, () -> FileCenter.change(state, system, OWNER, "POST", null, input, NOW));
        }
    }

    @Test
    void enforcesPerFilePersonalAndInstanceLimitsIncludingTrash() {
        configure(SystemState.DEFAULT_STORAGE);
        byte[] full = new byte[320 * 1024];
        byte[] remainder = new byte[192 * 1024];
        rejects(422, () -> create(OWNER, "", "过大", new byte[full.length + 1]));
        String first = create(OWNER, "", "甲", full);
        delete(first);
        create(OWNER, "", "乙", remainder);
        rejects(422, () -> create(OWNER, "", "丙", TEXT));
        create(SECOND, "", "甲", full);
        create(SECOND, "", "乙", remainder);
        rejects(422, () -> create(THIRD, "", "丙", TEXT));
        put(first, "purge", "甲");
        create(THIRD, "", "丙", full);
        assertThat(view(THIRD).usedBytes()).isEqualTo(full.length);
    }

    @Test
    void tighterPolicyAllowsReadAndRemovalButBlocksNewFiles() {
        String id = create(OWNER, "", "甲.bin", new byte[2049]);
        configure(new Storage(true, 1, 2));
        FileCenter.validate(state, system);
        assertThat(view(OWNER).maxFileBytes()).isEqualTo(1024);
        assertThat(view(OWNER).quotaBytes()).isEqualTo(2048);
        rejects(422, () -> create(OWNER, "", "乙", TEXT));
        assertThat(FileCenter.download(state, OWNER, id).preview()).isEqualTo("none");
        delete(id);
        put(id, "purge", "甲.bin");
        rejects(422, () -> create(OWNER, "", "乙", new byte[1025]));
        create(OWNER, "", "乙", new byte[1024]);
        configure(new Storage(false, 1, 2));
        assertThat(view(OWNER).uploadEnabled()).isFalse();
        rejects(409, () -> create(OWNER, "", "丙", TEXT));
    }

    @Test
    void rejectsForgedSnapshotsAndOverDeepDirectories() {
        String id = create(OWNER, "", "目录", null);
        Node item = state.items().get(0);
        for (Node invalid : List.of(item.replace(id, "循环", NOW.toString(), ""),
                item.replace("", "孤立回收组", NOW.toString(), UUID.randomUUID().toString()),
                item.replace("", "时间", "错误", ""))) {
            rejects(422, () -> FileCenter.validate(new State(List.of(invalid)), system));
        }
        String parent = id;
        for (int level = 2; level <= 12; level++) {
            parent = create(OWNER, parent, "目录", null);
        }
        String deepest = parent;
        rejects(422, () -> create(OWNER, deepest, "层数超限", TEXT));
    }

    @Test
    void previewsOnlySupportedTextAndBoundedDecodedPng() throws IOException {
        assertThat(preview("a.txt", TEXT)).isEqualTo("text");
        assertThat(preview("a.html", TEXT)).isEqualTo("none");
        assertThat(preview("a.svg", TEXT)).isEqualTo("none");
        assertThat(preview("b.txt", new byte[]{1, 0})).isEqualTo("none");
        assertThat(preview("c.txt", new byte[]{(byte) 0xff})).isEqualTo("none");
        assertThat(preview("假图.png", TEXT)).isEqualTo("none");
        assertThat(preview("正常.png", png(1024))).isEqualTo("png");
        assertThat(preview("超宽.png", png(1025))).isEqualTo("none");
    }

    private String preview(String name, byte[] data) {
        String id = create(OWNER, "", name, data);
        return FileCenter.download(state, OWNER, id).preview();
    }

    private static byte[] png(int width) throws IOException {
        var bytes = new ByteArrayOutputStream();
        try (var stream = new MemoryCacheImageOutputStream(bytes)) {
            var image = new BufferedImage(width, 1, BufferedImage.TYPE_INT_RGB);
            assertThat(ImageIO.write(image, "png", stream)).isTrue();
        }
        return bytes.toByteArray();
    }

    private void configure(Storage storage) {
        ObjectNode tree = JSON.valueToTree(system);
        tree.set("storage", JSON.valueToTree(storage));
        tree.set("users", JSON.valueToTree(List.of(new SystemState.User(SECOND, "第二人", "", List.of(), true),
                new SystemState.User(THIRD, "第三人", "", List.of(), true))));
        system = SystemService.parse(tree, SystemState.class);
    }

    private String create(String subject, String parent, String name, byte[] bytes) {
        state = FileCenter.change(state, system, subject, "POST", null, upload(parent, name, bytes), NOW);
        return state.items().get(state.items().size() - 1).id();
    }

    private static ObjectNode upload(String parent, String name, byte[] bytes) {
        return JSON.createObjectNode().put("parentId", parent).put("name", name)
                .put("folder", bytes == null).put("content", bytes == null ? "" : encoded(bytes));
    }

    private static String encoded(byte[] bytes) {
        return Base64.getEncoder().encodeToString(bytes);
    }

    private void put(String id, String action, String name) {
        var request = JSON.createObjectNode().put("action", action);
        if (name != null) {
            request.put(action.equals("purge") ? "confirmName" : "name", name);
        }
        state = FileCenter.change(state, system, OWNER, "PUT", id, request, NOW);
    }

    private void delete(String id) {
        state = FileCenter.change(state, system, OWNER, "DELETE", id, null, NOW);
    }

    private FileCenter.View view(String subject) {
        return FileCenter.view(state, subject, system.storage());
    }

    private static void rejects(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class, failure -> {
            assertThat(failure.status).isEqualTo(status);
            assertThat(failure.getCause()).isNull();
        });
    }
}
