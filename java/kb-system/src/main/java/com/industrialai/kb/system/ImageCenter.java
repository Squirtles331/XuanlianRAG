package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.zip.CRC32;
import java.util.zip.DataFormatException;
import java.util.zip.Inflater;

import com.fasterxml.jackson.databind.JsonNode;

/**
 * 小型头像和站点图片按空间保存在快照中。用户只能操作本人头像，站点图片沿用站点外观的授权。
 * 所有图片只接收裁剪后的 PNG 字节，不接受路径、URL、SVG 或其他可执行内容。
 */
final class ImageCenter {
    private static final int MAX_BYTES = 40 * 1024;
    private static final int MAX_SIDE = 96;
    private static final long SIGNATURE = 0x89504e470d0a1a0aL;

    private ImageCenter() {
    }

    record State(Map<String, String> avatars, String logo, String favicon) {
        State {
            avatars = Map.copyOf(avatars);
        }

        static State empty() {
            return new State(Map.of(), "", "");
        }

        @Override
        public String toString() {
            return "ImageCenter.State[已隐藏]";
        }
    }

    record View(String avatar, String logo, String favicon) {
        @Override
        public String toString() {
            return "ImageCenter.View[已隐藏]";
        }
    }

    static View view(State state, String subject) {
        return new View(state.avatars().getOrDefault(subject, ""), state.logo(), state.favicon());
    }

    static State removeUser(State state, String id) {
        if (!state.avatars().containsKey(id)) {
            return state;
        }
        var remaining = new HashMap<>(state.avatars());
        remaining.remove(id);
        return new State(remaining, state.logo(), state.favicon());
    }

    static void validate(SystemState space) {
        var members = new HashSet<String>();
        members.add(space.owner());
        space.users().forEach(user -> members.add(user.id()));
        State state = space.images();
        if (!members.containsAll(state.avatars().keySet())) {
            throw SystemFailure.conflict("头像关联的账号不存在");
        }
        state.avatars().values().forEach(ImageCenter::verifyStored);
        if (!state.logo().isEmpty()) {
            verifyStored(state.logo());
        }
        if (!state.favicon().isEmpty()) {
            verifyStored(state.favicon());
        }
    }

    private static void verifyStored(String content) {
        if (!content.equals(sanitize(content))) {
            throw invalid("快照中含有未经清理的图片");
        }
    }

    static State change(State state, String actor, String method, String section, String id, JsonNode input) {
        boolean personal = "avatar".equals(section) && id == null;
        boolean site = "brandImages".equals(section) && ("logo".equals(id) || "favicon".equals(id));
        boolean delete = "DELETE".equals(method) && input == null;
        if ((!personal && !site) || (!delete && !"PUT".equals(method))) {
            throw missing();
        }
        if (!delete && (input == null || !input.isObject() || input.size() != 1 || !input.path("content").isTextual())) {
            throw invalid("只允许提交裁剪后的 PNG 图片内容");
        }
        String content = delete ? "" : sanitize(input.path("content").textValue());
        if (personal) {
            if (delete) {
                return removeUser(state, actor);
            }
            var avatars = new HashMap<>(state.avatars());
            avatars.put(actor, content);
            return new State(avatars, state.logo(), state.favicon());
        }
        return "logo".equals(id) ? new State(state.avatars(), content, state.favicon())
                : new State(state.avatars(), state.logo(), content);
    }

    /**
     * 只支持画布输出的 8 位非交错 RGB/RGBA。验证块边界与 CRC 后，仅保留图头、像素和结束块。
     * 不解压色彩配置等附加块，以免在尺寸校验之前引入无界内存开销。禁止尾随字节和动画帧。
     */
    private static String sanitize(String content) {
        if (content == null || content.length() > (MAX_BYTES + 2) / 3 * 4) {
            throw badImage();
        }
        byte[] bytes;
        try {
            bytes = Base64.getDecoder().decode(content);
        } catch (IllegalArgumentException malformed) {
            throw badImage();
        }
        if (bytes.length < 57 || bytes.length > MAX_BYTES || !Base64.getEncoder().encodeToString(bytes).equals(content)) {
            throw badImage();
        }
        ByteBuffer png = ByteBuffer.wrap(bytes);
        if (png.getLong() != SIGNATURE) {
            throw badImage();
        }
        var clean = new ByteArrayOutputStream(bytes.length);
        clean.write(bytes, 0, 8);
        var compressed = new ByteArrayOutputStream();
        int side = 0;
        int stride = 0;
        while (png.remaining() >= 12) {
            int offset = png.position();
            int length = png.getInt();
            if (length < 0 || length > png.remaining() - 8) {
                throw badImage();
            }
            String type = new String(bytes, offset + 4, 4, StandardCharsets.US_ASCII);
            var crc = new CRC32();
            crc.update(bytes, offset + 4, length + 4);
            png.position(offset + 8 + length);
            if ((int) crc.getValue() != png.getInt() || side == 0 && !"IHDR".equals(type)) {
                throw badImage();
            }
            switch (type) {
                case "IHDR" -> {
                    if (offset != 8 || length != 13) {
                        throw badImage();
                    }
                    side = png.getInt(16);
                    int color = png.get(25);
                    if (side < 1 || side > MAX_SIDE || png.getInt(20) != side || png.get(24) != 8
                            || (color != 2 && color != 6) || png.get(26) != 0 || png.get(27) != 0 || png.get(28) != 0) {
                        throw badImage();
                    }
                    stride = 1 + side * (color == 2 ? 3 : 4);
                }
                case "IDAT" -> compressed.write(bytes, offset + 8, length);
                case "sRGB", "gAMA", "cHRM", "iCCP", "pHYs" -> {
                    if (compressed.size() != 0) {
                        throw badImage();
                    }
                    continue;
                }
                case "IEND" -> {
                    if (length != 0 || png.hasRemaining()) {
                        throw badImage();
                    }
                    checkPixels(compressed.toByteArray(), side, stride);
                    clean.write(bytes, offset, 12);
                    return Base64.getEncoder().encodeToString(clean.toByteArray());
                }
                default -> throw badImage();
            }
            clean.write(bytes, offset, length + 12);
        }
        throw badImage();
    }

    /** 每行由一个滤波类型字节与整行像素组成，额外读取一个字节以识别超量解压。 */
    private static void checkPixels(byte[] bytes, int side, int stride) {
        var inflater = new Inflater();
        try {
            inflater.setInput(bytes);
            byte[] pixels = new byte[side * stride + 1];
            int count = inflater.inflate(pixels);
            if (count != pixels.length - 1 || !inflater.finished() || inflater.getRemaining() != 0) {
                throw badImage();
            }
            for (int i = 0; i < count; i += stride) {
                if (Byte.toUnsignedInt(pixels[i]) > 4) {
                    throw badImage();
                }
            }
        } catch (DataFormatException malformed) {
            throw badImage();
        } finally {
            inflater.end();
        }
    }

    private static SystemFailure badImage() {
        return invalid("请选择边长不超过 96 像素、大小不超过 40 KiB 的正方形彩色 PNG 图片");
    }
}
