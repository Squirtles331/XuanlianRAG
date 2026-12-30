package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.UUID;
import java.util.zip.CRC32;
import java.util.zip.DeflaterOutputStream;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageOutputStream;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.ImageCenter.State;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/** 所有像素、账号都由测试生成，覆盖裁剪图传输、个人隔离、快照复核和恢复默认值。 */
class ImageCenterTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String USER = UUID.randomUUID().toString();
    private static final String OTHER = UUID.randomUUID().toString();

    @Test
    void viewsContainOnlyOwnPortraitAndTwoSharedPictures() throws Exception {
        String portrait = base64(png(96, 96, true));
        String logo = base64(png(32, 32, false));
        String favicon = base64(png(48, 48, true));
        State state = put(State.empty(), "avatar", null, portrait);
        state = put(state, "brandImages", "logo", logo);
        state = put(state, "brandImages", "favicon", favicon);
        assertThat(ImageCenter.view(state, USER)).isEqualTo(new ImageCenter.View(portrait, logo, favicon));
        var outsider = ImageCenter.view(state, OTHER);
        assertThat(outsider).isEqualTo(new ImageCenter.View("", logo, favicon));
        assertThat(JSON.writeValueAsString(outsider)).doesNotContain(USER, portrait, "avatars");
        assertThat(state.toString()).doesNotContain(USER, portrait, logo, favicon);
        assertThat(outsider.toString()).doesNotContain(logo, favicon);
        assertThat(state).isEqualTo(ImageCenter.removeUser(state, OTHER));
        var cleared = ImageCenter.removeUser(state, USER);
        assertThat(ImageCenter.view(cleared, USER)).isEqualTo(outsider);
        state = ImageCenter.change(state, USER, "DELETE", "avatar", null, null);
        assertThat(state).isEqualTo(cleared);
        state = ImageCenter.change(state, USER, "DELETE", "brandImages", "logo", null);
        assertThat(ImageCenter.view(state, USER)).isEqualTo(new ImageCenter.View("", "", favicon));
        state = ImageCenter.change(state, USER, "DELETE", "brandImages", "favicon", null);
        assertThat(state).isEqualTo(State.empty());
    }

    @Test
    void refusesUnknownImageSlotsUntrustedIdsAndNonTextBodies() throws Exception {
        var body = body(base64(png(8, 8, true)));
        rejects(404, () -> ImageCenter.change(State.empty(), USER, "PUT", "avatar", OTHER, body));
        rejects(404, () -> ImageCenter.change(State.empty(), USER, "PUT", "brandImages", "background", body));
        rejects(404, () -> ImageCenter.change(State.empty(), USER, "DELETE", "brandImages", null, null));
        rejects(404, () -> ImageCenter.change(State.empty(), USER, "POST", "avatar", null, body));
        rejects(404, () -> ImageCenter.change(State.empty(), USER, "DELETE", "avatar", null, body));
        rejects(422, () -> ImageCenter.change(State.empty(), USER, "PUT", "avatar", null, null));
        rejects(422, () -> ImageCenter.change(State.empty(), USER, "PUT", "avatar", null, body.deepCopy().put("content", 1)));
        rejects(422, () -> ImageCenter.change(State.empty(), USER, "PUT", "avatar", null, body.deepCopy().put("id", OTHER)));
    }

    @Test
    void stripsAncillaryMetadataAndRejectsNonCanonicalSnapshotsOrOrphanAvatars() throws Exception {
        byte[] pixels = png(36, 36, true);
        String withDpi = base64(concat(Arrays.copyOf(pixels, 33), chunk("pHYs", new byte[9]),
                Arrays.copyOfRange(pixels, 33, pixels.length)));
        State state = put(State.empty(), "avatar", null, withDpi);
        assertThat(state.avatars().get(USER)).isEqualTo(base64(pixels));
        ObjectNode node = JSON.valueToTree(SystemState.initial(USER));
        node.set("images", JSON.valueToTree(state));
        ImageCenter.validate(SystemService.parse(node, SystemState.class));
        ObjectNode images = (ObjectNode) node.get("images");
        images.put("logo", withDpi);
        rejects(422, () -> ImageCenter.validate(SystemService.parse(node, SystemState.class)));
        images.put("logo", "");
        ObjectNode avatars = (ObjectNode) images.get("avatars");
        avatars.put(OTHER, base64(pixels));
        rejects(409, () -> ImageCenter.validate(SystemService.parse(node, SystemState.class)));
        avatars.remove(OTHER);
        avatars.put(USER, "");
        rejects(422, () -> ImageCenter.validate(SystemService.parse(node, SystemState.class)));
    }

    @Test
    void rejectsOversizedMalformedAndTrailingInput() throws Exception {
        for (String content : new String[] { "", "data:image/png;base64,abc", "https://example.invalid/image.png",
                "A".repeat(55_000), base64("<svg/>".getBytes(StandardCharsets.UTF_8)), base64(png(97, 97, true)),
                base64(png(5, 6, false)), base64(new byte[40 * 1024 + 1]) }) {
            rejects(422, () -> put(State.empty(), "avatar", null, content));
        }
        byte[] original = png(16, 16, false);
        byte[] brokenCrc = original.clone();
        brokenCrc[29] ^= 1;
        byte[] badLength = original.clone();
        ByteBuffer.wrap(badLength).putInt(33, Integer.MAX_VALUE);
        for (byte[] bytes : new byte[][] { brokenCrc, badLength, Arrays.copyOf(original, original.length - 1),
                concat(original, new byte[1]), concat(Arrays.copyOf(original, 33), chunk("acTL", new byte[8]),
                        Arrays.copyOfRange(original, 33, original.length)) }) {
            rejects(422, () -> put(State.empty(), "brandImages", "logo", base64(bytes)));
        }
    }

    @Test
    void checksInflatedRowSizeFilterAndZlibBoundaries() throws Exception {
        byte[] header = Arrays.copyOf(png(1, 1, true), 33);
        byte[] end = chunk("IEND", new byte[0]);
        byte[] row = compress(new byte[5]);
        for (byte[] payload : new byte[][] { new byte[0], compress(new byte[4]), compress(new byte[100_000]),
                compress(new byte[] { 5, 0, 0, 0, 0 }), concat(row, row), Arrays.copyOf(row, row.length - 1) }) {
            String invalid = base64(concat(header, chunk("IDAT", payload), end));
            rejects(422, () -> put(State.empty(), "avatar", null, invalid));
        }
        String split = base64(concat(header, chunk("IDAT", Arrays.copyOf(row, 3)),
                chunk("IDAT", Arrays.copyOfRange(row, 3, row.length)), end));
        assertThat(put(State.empty(), "avatar", null, split).avatars().get(USER)).isEqualTo(split);
    }

    private static State put(State state, String section, String id, String content) {
        return ImageCenter.change(state, USER, "PUT", section, id, body(content));
    }

    private static ObjectNode body(String content) {
        return JSON.createObjectNode().put("content", content);
    }

    private static String base64(byte[] data) {
        return Base64.getEncoder().encodeToString(data);
    }

    private static byte[] png(int width, int height, boolean alpha) throws IOException {
        var bytes = new ByteArrayOutputStream();
        var image = new BufferedImage(width, height, alpha ? BufferedImage.TYPE_INT_ARGB : BufferedImage.TYPE_INT_RGB);
        image.setRGB(0, 0, 0xff205bd2);
        try (var output = new MemoryCacheImageOutputStream(bytes)) {
            assertThat(ImageIO.write(image, "png", output)).isTrue();
        }
        return bytes.toByteArray();
    }

    private static byte[] compress(byte[] input) throws IOException {
        var bytes = new ByteArrayOutputStream();
        try (var output = new DeflaterOutputStream(bytes)) {
            output.write(input);
        }
        return bytes.toByteArray();
    }

    private static byte[] chunk(String type, byte[] data) {
        var block = ByteBuffer.allocate(data.length + 12);
        block.putInt(data.length).put(type.getBytes(StandardCharsets.US_ASCII)).put(data);
        var crc = new CRC32();
        crc.update(block.array(), 4, data.length + 4);
        return block.putInt((int) crc.getValue()).array();
    }

    private static byte[] concat(byte[]... input) {
        var bytes = new ByteArrayOutputStream();
        for (byte[] part : input) {
            bytes.writeBytes(part);
        }
        return bytes.toByteArray();
    }

    private static void rejects(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }
}
