package com.industrialai.kb.system;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;

import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;

/**
 * 提取 Office Open XML 文件内的正文、可见工作表和幻灯片文字。
 * 仅处理受限的包内 XML，不还原版式，不执行公式、宏或外链，也不将包内路径映射到磁盘。
 */
final class OfficePreview {
    private static final int MAX_ENTRY = 512 * 1024;
    private static final int MAX_TOTAL = 2 * 1024 * 1024;
    private static final int MAX_TEXT = 32 * 1024;
    private static final String PREFIX = "http://schemas.openxmlformats.org/";
    private static final String WORD = PREFIX + "wordprocessingml/2006/main";
    private static final String SHEET = PREFIX + "spreadsheetml/2006/main";
    private static final String SLIDE = PREFIX + "presentationml/2006/main";
    private static final String DRAWING = PREFIX + "drawingml/2006/main";
    private static final String LINKS = PREFIX + "officeDocument/2006/relationships";
    private static final String RELS = PREFIX + "package/2006/relationships";
    private static final String TYPES = PREFIX + "package/2006/content-types";
    private final Map<String, byte[]> parts;
    private final DocumentBuilder parser;
    private final StringBuilder text = new StringBuilder();

    private OfficePreview(byte[] file) throws IOException, ParserConfigurationException {
        parts = unpack(file);
        // 禁用外部实体、模式、XInclude 与文档类型。解析异常不交给默认错误处理器输出原文。
        var factory = DocumentBuilderFactory.newDefaultNSInstance();
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        factory.setXIncludeAware(false);
        factory.setExpandEntityReferences(false);
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        factory.setAttribute("jdk.xml.maxElementDepth", 48);
        factory.setAttribute("jdk.xml.elementAttributeLimit", 96);
        parser = factory.newDocumentBuilder();
        parser.setErrorHandler(new DefaultHandler());
        parser.setEntityResolver((publicId, systemId) -> { throw new SAXException(); });
    }

    static String extract(String extension, byte[] bytes) {
        try {
            var document = new OfficePreview(bytes);
            switch (extension) {
                case "docx" -> document.word();
                case "xlsx" -> document.pages(true);
                case "pptx" -> document.pages(false);
                default -> { return null; }
            }
            String result = document.text.toString().strip();
            return result.isEmpty() ? null : result;
        } catch (IOException | ParserConfigurationException | SAXException | RuntimeException unsupported) {
            // 损坏、加密、超限或不支持的文档仍可下载，不能发送带异常细节的半份预览。
            return null;
        }
    }

    private static Map<String, byte[]> unpack(byte[] file) throws IOException {
        require(file.length >= 22 && file.length <= 320 * 1024);
        var header = ByteBuffer.wrap(file).order(ByteOrder.LITTLE_ENDIAN);
        int end = file.length - 22;
        require(header.getInt(end) == 0x06054b50 && header.getShort(end + 20) == 0);
        int entries = Short.toUnsignedInt(header.getShort(end + 10));
        int central = header.getInt(end + 16);
        require(entries > 0 && entries <= 128 && central > 0 && central < end
                && header.getInt(end + 12) == end - central && header.getInt(central) == 0x02014b50);
        var names = new HashSet<String>();
        var result = new HashMap<String, byte[]>();
        int remaining = MAX_TOTAL;
        try (var input = new ZipInputStream(new ByteArrayInputStream(file))) {
            ZipEntry entry;
            while ((entry = input.getNextEntry()) != null) {
                String name = entry.getName();
                require(names.size() < entries && name.length() <= 256 && names.add(name)
                        && !name.contains("..") && !name.contains("\\") && !name.startsWith("/")
                        && !name.contains(":") && !name.endsWith("vbaProject.bin"));
                // 不能相信本地文件头声明的长度。对忽略的图片等附件也计入总解压量和压缩比。
                int limit = Math.min(remaining, MAX_ENTRY);
                byte[] bytes = input.readNBytes(limit + 1);
                require(bytes.length <= limit && bytes.length <= 100L * entry.getCompressedSize());
                remaining -= bytes.length;
                if (name.endsWith(".xml") || name.endsWith(".rels")) {
                    result.put(name, bytes);
                }
            }
        }
        require(names.size() == entries && result.containsKey("[Content_Types].xml"));
        return result;
    }

    private Element root(String part, String namespace, String name) throws IOException, SAXException {
        byte[] bytes = parts.get(part);
        require(bytes != null);
        Element element = parser.parse(new ByteArrayInputStream(bytes)).getDocumentElement();
        require(is(element, namespace, name));
        return element;
    }

    private Element main(String part, String namespace, String name, String type) throws IOException, SAXException {
        String mime = "application/vnd.openxmlformats-officedocument." + type + ".main+xml";
        boolean matched = false;
        for (Element entry : children(root("[Content_Types].xml", TYPES, "Types"), "Override")) {
            if (("/" + part).equals(entry.getAttribute("PartName"))) {
                require(!matched && mime.equals(entry.getAttribute("ContentType")));
                matched = true;
            }
        }
        require(matched);
        return root(part, namespace, name);
    }

    private void word() throws IOException, SAXException {
        Element document = main("word/document.xml", WORD, "document", "wordprocessingml.document");
        words(one(document, "body"), WORD, text);
    }

    private void pages(boolean spreadsheet) throws IOException, SAXException {
        String base = spreadsheet ? "xl/" : "ppt/";
        String main = spreadsheet ? "workbook" : "presentation";
        String kind = spreadsheet ? "worksheet" : "slide";
        String pattern = spreadsheet ? "worksheets/sheet[1-9][0-9]{0,5}\\.xml" : "slides/slide[1-9][0-9]{0,5}\\.xml";
        Element document = main(base + main + ".xml", spreadsheet ? SHEET : SLIDE, main,
                spreadsheet ? "spreadsheetml.sheet" : "presentationml.presentation");
        Element relations = root(base + "_rels/" + main + ".xml.rels", RELS, "Relationships");
        Map<String, String> targets = new HashMap<>();
        for (Element link : children(relations, "Relationship")) {
            if (!(LINKS + "/" + kind).equals(link.getAttribute("Type"))) {
                continue;
            }
            String target = link.getAttribute("Target");
            if (target.startsWith("/" + base)) {
                target = target.substring(base.length() + 1);
            }
            String mode = link.getAttribute("TargetMode");
            require((mode.isEmpty() || mode.equals("Internal")) && target.matches(pattern));
            require(targets.putIfAbsent(link.getAttribute("Id"), base + target) == null);
        }
        var strings = spreadsheet ? sharedStrings() : List.<String>of();
        var used = new HashSet<String>();
        int number = 0;
        // 从文档目录按声明顺序读取，未关联的旧页、隐藏页、备注和嵌入对象不进入预览。
        var pages = children(one(document, spreadsheet ? "sheets" : "sldIdLst"), spreadsheet ? "sheet" : "sldId");
        for (Element page : pages) {
            number++;
            String part = targets.get(page.getAttributeNS(LINKS, "id"));
            require(part != null && used.add(part));
            if (spreadsheet) {
                if (!page.hasAttribute("state") || page.getAttribute("state").equals("visible")) {
                    text.append("\n工作表 · ").append(page.getAttribute("name")).append('\n');
                    sheet(root(part, SHEET, "worksheet"), strings);
                }
            } else {
                var slide = root(part, SLIDE, "sld");
                if (!slide.hasAttribute("show") || List.of("1", "true").contains(slide.getAttribute("show"))) {
                    text.append("\n幻灯片 ").append(number).append('\n');
                    words(one(slide, "cSld"), DRAWING, text);
                }
            }
            require(text.length() <= MAX_TEXT);
        }
    }

    private List<String> sharedStrings() throws IOException, SAXException {
        List<String> values = new ArrayList<>();
        if (parts.containsKey("xl/sharedStrings.xml")) {
            for (Element item : children(root("xl/sharedStrings.xml", SHEET, "sst"), "si")) {
                var value = new StringBuilder();
                words(item, SHEET, value);
                values.add(value.toString());
            }
        }
        return values;
    }

    private void sheet(Element sheet, List<String> strings) throws IOException {
        for (Element row : children(one(sheet, "sheetData"), "row")) {
            if (hidden(row)) {
                continue;
            }
            for (Element cell : children(row, "c")) {
                // 只展示已保存的值，绝不解释公式。附单元格坐标避免空列压缩造成误读。
                String address = cell.getAttribute("r");
                require(address.matches("[A-Z]{1,3}[1-9][0-9]{0,6}"));
                String type = cell.getAttribute("t");
                text.append(address).append(" = ");
                if ("inlineStr".equals(type)) {
                    words(one(cell, "is"), SHEET, text);
                } else {
                    var values = children(cell, "v");
                    require(values.size() <= 1);
                    String value = values.isEmpty() ? "" : values.get(0).getTextContent();
                    if ("s".equals(type)) {
                        require(value.matches("[0-9]{1,5}"));
                        value = strings.get(Integer.parseInt(value));
                    }
                    text.append(value);
                }
                text.append('\t');
                require(text.length() <= MAX_TEXT);
            }
            text.append('\n');
        }
    }

    private static boolean hidden(Element row) {
        return "1".equals(row.getAttribute("hidden")) || "true".equals(row.getAttribute("hidden"));
    }

    private static void words(Element node, String namespace, StringBuilder output) throws IOException {
        if (is(node, namespace, "t")) {
            output.append(node.getTextContent());
        } else if (is(node, namespace, "br")) {
            output.append('\n');
        } else if (is(node, namespace, "tab")) {
            output.append('\t');
        } else {
            for (Node item = node.getFirstChild(); item != null; item = item.getNextSibling()) {
                if (item instanceof Element element) {
                    words(element, namespace, output);
                }
            }
            if (is(node, namespace, "p")) {
                output.append('\n');
            }
        }
        require(output.length() <= MAX_TEXT);
    }

    private static Element one(Element parent, String name) throws IOException {
        var elements = children(parent, name);
        require(elements.size() == 1);
        return elements.get(0);
    }

    private static List<Element> children(Element parent, String name) throws IOException {
        var result = new ArrayList<Element>();
        for (Node node = parent.getFirstChild(); node != null; node = node.getNextSibling()) {
            if (node instanceof Element child && is(child, parent.getNamespaceURI(), name)) {
                require(result.size() < 4096);
                result.add(child);
            }
        }
        return result;
    }

    private static boolean is(Element node, String namespace, String name) {
        return namespace.equals(node.getNamespaceURI()) && name.equals(node.getLocalName());
    }

    private static void require(boolean condition) throws IOException {
        if (!condition) {
            throw new IOException("文档结构不支持预览");
        }
    }
}
