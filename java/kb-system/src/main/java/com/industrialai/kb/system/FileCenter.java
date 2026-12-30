package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 本机用户的私有小文件中心。
 *
 * <p>目录只靠标识关联，名称从不解释为磁盘路径。文件字节仅存在受限的系统快照内，
 * 列表只投影当前主体的元数据，下载须经独立授权读取。
 */
final class FileCenter {

    private static final int MAX_FILE = 320 * 1024;
    private static final int MAX_USER = 512 * 1024;
    private static final int MAX_TOTAL = 1024 * 1024;
    private static final Pattern DEVICE = Pattern.compile("(con|prn|aux|nul|com[0-9]|lpt[0-9])(\\..*)?");
    private static final Set<String> TEXT = Set.of("txt", "md", "csv", "tsv", "log", "json", "yaml", "yml");

    private FileCenter() {
    }

    record State(List<Node> items) {
        State {
            items = List.copyOf(items);
        }
    }

    /** trashId 为空表示正常，非空表示随指定根项一起回收，只允许整组恢复或清除。 */
    record Node(String id, String owner, String parentId, String name, boolean folder, String content,
            String updatedAt, String trashId) {

        boolean active() {
            return trashId.isEmpty();
        }

        int bytes() {
            return content.length() / 4 * 3 - (content.endsWith("==") ? 2 : content.endsWith("=") ? 1 : 0);
        }

        Node replace(String parent, String label, String time, String trash) {
            return new Node(id, owner, parent, label, folder, content, time, trash);
        }

        @Override
        public String toString() {
            return "Node[redacted]";
        }
    }

    record View(List<Item> items, int usedBytes, int quotaBytes, int maxFileBytes, boolean uploadEnabled,
            int fileCount, int folderCount, int trashCount) {
    }

    record Item(String id, String name, String parentId, boolean folder, int size, String updatedAt, boolean deleted) {
    }

    record Download(String name, String content, String preview, @JsonInclude(JsonInclude.Include.NON_NULL) String officeText) {
        Download(String name, String content, String preview) {
            this(name, content, preview, null);
        }

        @Override
        public String toString() {
            return "Download[redacted]";
        }
    }

    private record Create(String parentId, String name, boolean folder, String content) {
        @Override
        public String toString() {
            return "Create[redacted]";
        }
    }

    private record Rename(String action, String name) {
    }

    private record Restore(String action) {
    }

    private record Purge(String action, String confirmName) {
    }

    static State initial() {
        return new State(List.of());
    }

    static State removeUser(State data, String subject) {
        if (data.items.stream().anyMatch(item -> item.owner.equals(subject))) {
            throw conflict("请先由用户本人清空私有文件、文件夹和回收站");
        }
        return data;
    }

    /**
     * 同时检查恢复的快照和每次写入的候选快照。
     *
     * <p>固定容量是数据格式的约束。管理员可调容量只在新增文件时检查，避免收紧配额后
     * 既有文件无法恢复、删除或下载。回收站中仍保留原始字节，必须计入配额。
     */
    static void validate(State data, SystemState state) {
        if (data.items.size() > 1024) {
            throw invalid("文件中心总条目数已达上限");
        }
        var owners = new HashSet<String>();
        owners.add(state.owner());
        state.users().forEach(user -> owners.add(user.id()));
        var index = new HashMap<String, Node>();
        var names = new HashSet<List<String>>();
        var counts = new HashMap<String, Integer>();
        var usage = new HashMap<String, Integer>();
        int total = 0;
        for (Node row : data.items) {
            try {
                if (!ProtocolJson.uuid(row.id).toString().equals(row.id)
                        || !Instant.parse(row.updatedAt).toString().equals(row.updatedAt)) {
                    throw invalid("文件标识或时间格式错误");
                }
            } catch (IllegalArgumentException | DateTimeParseException malformed) {
                throw invalid("文件标识或时间格式错误");
            }
            if (!owners.contains(row.owner) || index.put(row.id, row) != null) {
                throw invalid("文件归属或标识无效");
            }
            String normalized = checkedName(row.name);
            if (row.active() && !names.add(List.of(row.owner, row.parentId, normalized))) {
                throw conflict("当前目录已存在同名文件或文件夹");
            }
            if (counts.merge(row.owner, 1, Integer::sum) > 256) {
                throw invalid("每人最多保存 256 项，请先清理回收站");
            }
            int size = checkedSize(row.folder, row.content);
            total += size;
            if (total > MAX_TOTAL || usage.merge(row.owner, size, Integer::sum) > MAX_USER) {
                throw invalid("文件中心容量不足，请先清理回收站");
            }
        }
        for (Node row : data.items) {
            checkParents(index, row);
        }
    }

    private static void checkParents(Map<String, Node> index, Node row) {
        Node cursor = row;
        // 回收组的根必须挂在正常目录下，成员的父目录必须属于同一组。深度限制也会拒绝循环。
        for (int depth = 1; depth <= 12; depth++) {
            String expectedTrash = cursor.id.equals(cursor.trashId) ? "" : cursor.trashId;
            if (cursor.parentId.isEmpty()) {
                if (!expectedTrash.isEmpty()) {
                    throw invalid("回收站记录不完整");
                }
                return;
            }
            Node parent = index.get(cursor.parentId);
            if (parent == null || !parent.folder || !parent.owner.equals(row.owner)
                    || !parent.trashId.equals(expectedTrash)) {
                throw invalid("文件目录关系无效");
            }
            cursor = parent;
        }
        throw invalid("文件和目录层级不能超过 12 层");
    }

    private static String checkedName(String name) {
        String key = Normalizer.normalize(name, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        if (!ProtocolJson.textWithin(name, 1, 120) || key.isBlank() || !key.equals(key.strip())
                || key.endsWith(".") || DEVICE.matcher(key).matches()
                || key.codePoints().anyMatch(c -> "\\/:*?\"<>|".indexOf(c) >= 0 || Character.isISOControl(c)
                        || Character.getType(c) == Character.FORMAT || c == 0x2028 || c == 0x2029)) {
            throw invalid("名称须为 1 至 120 个字符，不能包含路径、设备名或特殊控制字符");
        }
        return key;
    }

    /** 用本人可见的目录预检暂存请求，合并时仍须按最新快照执行完整的创建与容量校验。 */
    static void checkUpload(View view, String parentId, String name, int size) {
        if (!view.uploadEnabled()) {
            throw conflict("管理员已暂停文件上传");
        }
        if (size < 1 || size > MAX_FILE || size > view.maxFileBytes() || size > view.quotaBytes() - view.usedBytes()) {
            throw invalid("文件超过单文件上限或个人剩余容量");
        }
        String key = checkedName(name);
        boolean found = parentId.isEmpty();
        for (Item row : view.items()) {
            if (!row.deleted()) {
                if (row.folder() && row.id().equals(parentId)) {
                    found = true;
                }
                if (row.parentId().equals(parentId) && checkedName(row.name()).equals(key)) {
                    throw conflict("当前目录已存在同名文件或文件夹");
                }
            }
        }
        if (!found) {
            throw missing();
        }
    }

    private static int checkedSize(boolean folder, String content) {
        if (folder && content.isEmpty()) {
            return 0;
        }
        if (folder || content.isEmpty() || content.length() > (MAX_FILE + 2) / 3 * 4) {
            throw invalid("文件夹不可携带内容，文件须为 1 字节至 320 KiB");
        }
        try {
            byte[] bytes = Base64.getDecoder().decode(content);
            if (bytes.length > MAX_FILE || !Base64.getEncoder().encodeToString(bytes).equals(content)) {
                throw invalid("文件超限或编码不规范");
            }
            return bytes.length;
        } catch (IllegalArgumentException malformed) {
            throw invalid("文件编码无效");
        }
    }

    static View view(State data, String subject, SystemState.Storage storage) {
        var mine = new HashMap<String, Node>();
        data.items.stream().filter(node -> node.owner.equals(subject)).forEach(node -> mine.put(node.id, node));
        int used = 0;
        var sizes = new HashMap<String, Integer>();
        for (Node node : mine.values()) {
            if (!node.folder) {
                int size = node.bytes();
                used += size;
                // 已单独回收的文件不再占用原目录的显示大小，仍占用个人空间。
                for (Node item = node; item != null; item = mine.get(item.parentId)) {
                    sizes.merge(item.id, size, Integer::sum);
                    if (item.id.equals(item.trashId)) {
                        break;
                    }
                }
            }
        }
        List<Item> items = new ArrayList<>();
        int folders = 0;
        int files = 0;
        int trash = 0;
        for (Node node : data.items) {
            if (!mine.containsKey(node.id) || !node.active() && !node.id.equals(node.trashId)) {
                continue;
            }
            if (!node.active()) {
                trash++;
            } else if (node.folder) {
                folders++;
            } else {
                files++;
            }
            items.add(new Item(node.id, node.name, node.parentId, node.folder, sizes.getOrDefault(node.id, 0),
                    node.updatedAt, !node.active()));
        }
        return new View(List.copyOf(items), used, storage.quotaKiB() * 1024, storage.maxFileKiB() * 1024,
                storage.uploadEnabled(), files, folders, trash);
    }

    /** 只按已验证主体查找，其他用户的对象和不存在的对象使用同一错误。 */
    private static Node owned(State data, String subject, String id) {
        return data.items.stream().filter(row -> row.owner.equals(subject) && row.id.equals(id))
                .findFirst().orElseThrow(SystemFailure::missing);
    }

    static State change(State data, SystemState state, String subject, String method, String id,
            JsonNode input, Instant now) {
        String time = now.toString();
        var items = new ArrayList<>(data.items);
        if (method.equals("POST") && id == null) {
            var create = SystemService.parse(input, Create.class);
            if (!create.parentId.isEmpty()) {
                Node parent = owned(data, subject, create.parentId);
                if (!parent.folder || !parent.active()) {
                    throw missing();
                }
            }
            if (!create.folder) {
                var policy = state.storage();
                if (!policy.uploadEnabled()) {
                    throw conflict("管理员已暂停文件上传");
                }
                int size = checkedSize(false, create.content);
                int used = data.items.stream().filter(row -> row.owner.equals(subject)).mapToInt(Node::bytes).sum();
                if (size > policy.maxFileKiB() * 1024 || used + size > policy.quotaKiB() * 1024) {
                    throw invalid("文件超过单文件上限或个人剩余容量");
                }
            }
            items.add(new Node(UUID.randomUUID().toString(), subject, create.parentId, create.name,
                    create.folder, create.content, time, ""));
        } else {
            Node row = owned(data, subject, id);
            if (method.equals("DELETE") && row.active() && input == null) {
                recycle(items, row, time);
            } else if (method.equals("PUT")) {
                update(items, row, input, time);
            } else {
                throw missing();
            }
        }
        var result = new State(items);
        validate(result, state);
        return result;
    }

    private static void update(List<Node> items, Node row, JsonNode input, String time) {
        String action = input.path("action").asText();
        if (row.active() && action.equals("rename")) {
            var rename = SystemService.parse(input, Rename.class);
            items.set(items.indexOf(row), row.replace(row.parentId, rename.name, time, ""));
        } else if (row.id.equals(row.trashId) && action.equals("restore")) {
            SystemService.parse(input, Restore.class);
            items.replaceAll(item -> item.owner.equals(row.owner) && item.trashId.equals(row.id)
                    ? item.replace(item.parentId, item.name, time, "") : item);
        } else if (row.id.equals(row.trashId) && action.equals("purge")) {
            var purge = SystemService.parse(input, Purge.class);
            if (!row.name.equals(purge.confirmName)) {
                throw invalid("请准确输入待删除的名称");
            }
            items.removeIf(item -> item.owner.equals(row.owner) && item.trashId.equals(row.id));
        } else {
            throw invalid("文件操作与当前状态不符");
        }
    }

    private static void recycle(List<Node> items, Node row, String time) {
        var group = new HashSet<>(Set.of(row.id));
        boolean added;
        do {
            added = false;
            for (Node item : items) {
                if (item.owner.equals(row.owner) && item.active() && group.contains(item.parentId)) {
                    added |= group.add(item.id);
                }
            }
        } while (added);
        items.replaceAll(item -> {
            if (group.contains(item.id)) {
                return item.replace(item.parentId, item.name, time, row.id);
            }
            // 先前独立回收的条目不可随父目录清除。将其恢复位置改为根目录。
            return group.contains(item.parentId) ? item.replace("", item.name, item.updatedAt, item.trashId) : item;
        });
    }

    static Download download(State data, String subject, String id) {
        Node item = owned(data, subject, id);
        if (item.folder || !item.active()) {
            throw missing();
        }
        byte[] bytes = Base64.getDecoder().decode(item.content);
        String extension = item.name.substring(item.name.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
        String preview = "none";
        if (extension.equals("png") && validImage(bytes, "png")) {
            preview = "png";
        } else if ((extension.equals("jpeg") || extension.equals("jpg")) && validImage(bytes, "jpeg")) {
            preview = "jpeg";
        } else if (extension.equals("wav") && pcmWave(bytes)) {
            preview = "wav";
        } else if (extension.equals("mp4") && localVideo(bytes)) {
            preview = "mp4";
        } else if (extension.equals("pdf") && pdfEnvelope(bytes)) {
            preview = "pdf";
        } else if (extension.equals("docx") || extension.equals("xlsx") || extension.equals("pptx")) {
            String text = OfficePreview.extract(extension, bytes);
            if (text != null) {
                return new Download(item.name, item.content, "office", text);
            }
        } else if (TEXT.contains(extension)) {
            try {
                var text = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes));
                if (text.chars().noneMatch(c -> Character.isISOControl(c) && "\r\n\t".indexOf(c) < 0)) {
                    preview = "text";
                }
            } catch (CharacterCodingException malformed) {
                preview = "none";
            }
        }
        return new Download(item.name, item.content, preview);
    }

    /** 只识别 PDF 的文件头和结束标记。正文交给浏览器本机的 PDF.js 绘制，不以内嵌文档形式打开。 */
    private static boolean pdfEnvelope(byte[] bytes) {
        if (bytes.length < 20 || !new String(bytes, 0, 8, StandardCharsets.ISO_8859_1)
                .matches("%PDF-(1[.][0-7]|2[.]0)") || bytes[8] != '\n' && bytes[8] != '\r') {
            return false;
        }
        int end = bytes.length;
        while (end > 8 && (bytes[end - 1] == '\r' || bytes[end - 1] == '\n'
                || bytes[end - 1] == ' ' || bytes[end - 1] == '\t')) {
            end--;
        }
        return end >= 20 && new String(bytes, end - 5, 5, StandardCharsets.ISO_8859_1).equals("%%EOF");
    }

    /** 只允许含本地媒体数据的常规 MP4。所有轨道必须只有一个指向本文件的数据引用。 */
    private static boolean localVideo(byte[] bytes) {
        try {
            var file = ByteBuffer.wrap(bytes);
            var brand = box(file, "ftyp");
            if (file.getInt(4) != 0x66747970 || brand.remaining() < 8 || !box(file, "mdat").hasRemaining()) {
                return false;
            }
            var tracks = boxes(box(file, "moov"), "trak");
            if (tracks.isEmpty() || tracks.size() > 4) {
                return false;
            }
            boolean video = false;
            for (var track : tracks) {
                var media = box(track, "mdia");
                int subtype = box(media, "hdlr").getInt(8);
                if (subtype != 0x76696465 && subtype != 0x736f756e) {
                    return false;
                }
                video |= subtype == 0x76696465;
                var ref = box(box(box(media, "minf"), "dinf"), "dref");
                // dref 中的 url 全框标志位 1 表示无外部路径的自包含媒体。
                if (ref.remaining() != 20 || ref.getInt(4) != 1 || ref.getInt(8) != 12
                        || ref.getInt(12) != 0x75726c20 || ref.getInt(16) != 1) {
                    return false;
                }
            }
            return video;
        } catch (IllegalArgumentException | IndexOutOfBoundsException malformed) {
            return false;
        }
    }

    private static ByteBuffer box(ByteBuffer parent, String name) {
        var matches = boxes(parent, name);
        if (matches.size() != 1) {
            throw new IllegalArgumentException();
        }
        return matches.get(0);
    }

    /** 只解析固定层级的短框，拒绝越界长度、扩展长度和过多同级框。 */
    private static List<ByteBuffer> boxes(ByteBuffer parent, String name) {
        var result = new ArrayList<ByteBuffer>();
        int code = ByteBuffer.wrap(name.getBytes(StandardCharsets.US_ASCII)).getInt();
        int count = 0;
        for (int offset = 0; offset < parent.limit();) {
            int size = parent.getInt(offset);
            if (size < 8 || size > parent.limit() - offset || ++count > 128) {
                throw new IllegalArgumentException();
            }
            if (parent.getInt(offset + 4) == code) {
                result.add(parent.slice(offset + 8, size - 8));
            }
            offset += size;
        }
        return result;
    }

    /** 仅预览短小、标准无扩展的单声道或双声道 PCM WAV，避免调用通用媒体探测器。 */
    private static boolean pcmWave(byte[] bytes) {
        if (bytes.length <= 44) {
            return false;
        }
        var data = ByteBuffer.wrap(bytes).order(java.nio.ByteOrder.LITTLE_ENDIAN);
        int channels = data.getShort(22);
        int rate = data.getInt(24);
        int bits = data.getShort(34);
        int frame = channels * bits / 8;
        return data.getInt(0) == 0x46464952 && data.getInt(4) == bytes.length - 8
                && data.getInt(8) == 0x45564157 && data.getInt(12) == 0x20746D66
                && data.getInt(16) == 16 && data.getShort(20) == 1
                && (channels == 1 || channels == 2) && rate >= 8000 && rate <= 48000
                && (bits == 8 || bits == 16) && data.getInt(28) == rate * frame && data.getShort(32) == frame
                && data.getInt(36) == 0x61746164 && data.getInt(40) == bytes.length - 44
                && (bytes.length - 44) % frame == 0;
    }

    /** 在读取像素前限制宽高。仅从内存按指定格式解码，不根据扩展名直接信任文件内容。 */
    private static boolean validImage(byte[] bytes, String format) {
        var readers = ImageIO.getImageReadersByFormatName(format);
        if (!readers.hasNext()) {
            return false;
        }
        var reader = readers.next();
        try (var stream = new MemoryCacheImageInputStream(new ByteArrayInputStream(bytes))) {
            reader.setInput(stream, true, true);
            return reader.getWidth(0) <= 1024 && reader.getHeight(0) <= 1024 && reader.read(0) != null;
        } catch (IOException | RuntimeException invalidImage) {
            return false;
        } finally {
            reader.dispose();
        }
    }
}
