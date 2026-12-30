package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

/** 只用内存构造小型 Office 包，核对内容提取、隐藏页、省略可执行内容和失败回退。 */
class OfficePreviewTest {
    private static final String NS = "http://schemas.openxmlformats.org/";
    private static final String LINKS = NS + "officeDocument/2006/relationships";
    private static final String SHEET = NS + "spreadsheetml/2006/main";
    private static final String SLIDE = NS + "presentationml/2006/main";

    @Test
    void visibleWordTextRoundTripsThroughFileDownload() throws IOException {
        var parts = word("<w:p><w:r><w:t>装配 &amp; 质量</w:t><w:tab/><w:t>&lt;示例&gt;</w:t></w:r></w:p>"
                + "<w:p><w:instrText>不显示域代码</w:instrText><w:r><w:t>下一段</w:t></w:r></w:p>");
        String content = Base64.getEncoder().encodeToString(archive(parts));
        var file = new FileCenter.Node("1", "owner", "", "说明.docx", false, content, Instant.EPOCH.toString(), "");
        var state = new FileCenter.State(List.of(file));
        var download = FileCenter.download(state, "owner", "1");
        assertThat(download.content()).isEqualTo(content);
        assertThat(download.preview()).isEqualTo("office");
        assertThat(download.officeText()).isEqualTo("装配 & 质量\t<示例>\n下一段");
        assertThat(download.toString()).doesNotContain("装配", content);
        assertThat(OfficePreview.extract("pptx", archive(parts))).isNull();
    }

    @Test
    void spreadsheetDisplaysAddressesAndSavedValuesWithoutFormulasOrHiddenSheets() throws IOException {
        var parts = types("xl/workbook.xml", "spreadsheetml.sheet");
        parts.put("xl/workbook.xml", "<workbook xmlns=\"" + SHEET + "\" xmlns:r=\"" + LINKS + "\">"
                + "<sheets><sheet name=\"产量\" r:id=\"id2\"/><sheet name=\"隐藏表\" state=\"hidden\" r:id=\"id1\"/>"
                + "</sheets></workbook>");
        parts.put("xl/_rels/workbook.xml.rels", relationships("worksheet", "worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml"));
        parts.put("xl/sharedStrings.xml", "<sst xmlns=\"" + SHEET + "\"><si><r><t>示例</t></r><r><t>工厂</t></r></si></sst>");
        parts.put("xl/worksheets/sheet1.xml", sheet("<row><c r=\"A1\"><v>不应出现</v></c></row>"));
        parts.put("xl/worksheets/sheet2.xml", sheet("<row><c r=\"A1\" t=\"s\"><v>0</v></c>"
                + "<c r=\"C1\" t=\"inlineStr\"><is><t>车间</t></is></c><c r=\"D1\"><f>2+3</f><v>5</v></c></row>"
                + "<row hidden=\"1\"><c r=\"B2\"><v>不应出现</v></c></row>"));
        assertThat(OfficePreview.extract("xlsx", archive(parts)))
                .isEqualTo("工作表 · 产量\nA1 = 示例工厂\tC1 = 车间\tD1 = 5");
        parts.remove("xl/sharedStrings.xml");
        assertThat(OfficePreview.extract("xlsx", archive(parts))).isNull();
    }

    @Test
    void slideOrderFollowsThePresentationAndExternalTargetsAreRejected() throws IOException {
        var parts = types("ppt/presentation.xml", "presentationml.presentation");
        parts.put("ppt/presentation.xml", "<p:presentation xmlns:p=\"" + SLIDE + "\" xmlns:r=\"" + LINKS + "\">"
                + "<p:sldIdLst><p:sldId r:id=\"id2\"/><p:sldId r:id=\"id1\"/></p:sldIdLst></p:presentation>");
        parts.put("ppt/_rels/presentation.xml.rels", relationships("slide", "slides/slide1.xml", "slides/slide2.xml"));
        parts.put("ppt/slides/slide1.xml", slide("末页"));
        parts.put("ppt/slides/slide2.xml", slide("首页"));
        assertThat(OfficePreview.extract("pptx", archive(parts))).isEqualTo("幻灯片 1\n首页\n\n幻灯片 2\n末页");
        parts.put("ppt/slides/slide1.xml", slide("末页").replace("<p:sld ", "<p:sld show=\"0\" "));
        assertThat(OfficePreview.extract("pptx", archive(parts))).isEqualTo("幻灯片 1\n首页");
        parts.put("ppt/_rels/presentation.xml.rels", relationships("slide", "slides/slide1.xml", "https://example.invalid"));
        assertThat(OfficePreview.extract("pptx", archive(parts))).isNull();
    }

    @Test
    void malformedAndOversizedDocumentsFallBackToTheOriginalDownload() throws IOException {
        var parts = word("<w:p><w:t>示例</w:t></w:p>");
        var complete = archive(parts);
        assertThat(OfficePreview.extract("docx", Arrays.copyOf(complete, complete.length - 1))).isNull();
        String path = "word/document.xml";
        String document = parts.get(path);
        for (String invalid : List.of("<w:document>", "<!DOCTYPE document [<!ENTITY a 'x'>]>" + document,
                document.replace("示例", "<a>".repeat(50) + "</a>".repeat(50)),
                document.replace("示例", "X".repeat(100_000)),
                document.replace("示例", "X".repeat(600_000)))) {
            parts.put(path, invalid);
            assertThat(OfficePreview.extract("docx", archive(parts))).isNull();
        }
        parts.put(path, document);
        parts.put("word/vbaProject.bin", "fixture");
        assertThat(OfficePreview.extract("docx", archive(parts))).isNull();
        parts.remove("word/vbaProject.bin");
        for (int i = 0; i < 127; i++) {
            parts.put("extra-" + i, "fixture");
        }
        assertThat(OfficePreview.extract("docx", archive(parts))).isNull();
        String content = Base64.getEncoder().encodeToString(archive(parts));
        var file = new FileCenter.Node(UUID.randomUUID().toString(), "owner", "", "说明.docx",
                false, content, Instant.EPOCH.toString(), "");
        var download = FileCenter.download(new FileCenter.State(List.of(file)), "owner", file.id());
        assertThat(download.preview()).isEqualTo("none");
        assertThat(download.content()).isEqualTo(content);
        assertThat(new ObjectMapper().valueToTree(download).has("officeText")).isFalse();
    }

    private static Map<String, String> word(String body) {
        var parts = types("word/document.xml", "wordprocessingml.document");
        parts.put("word/document.xml", "<w:document xmlns:w=\"" + NS + "wordprocessingml/2006/main\">"
                + "<w:body>" + body + "</w:body></w:document>");
        return parts;
    }

    private static String sheet(String rows) {
        return "<worksheet xmlns=\"" + SHEET + "\"><sheetData>" + rows + "</sheetData></worksheet>";
    }

    private static String slide(String title) {
        return "<p:sld xmlns:p=\"" + SLIDE + "\" xmlns:a=\"" + NS + "drawingml/2006/main\">"
                + "<p:cSld><a:p><a:r><a:t>" + title + "</a:t></a:r></a:p></p:cSld></p:sld>";
    }

    private static String relationships(String kind, String first, String second) {
        String prefix = "<Relationship Type=\"" + LINKS + "/" + kind + "\" Id=\"id";
        return "<Relationships xmlns=\"" + NS + "package/2006/relationships\">"
                + prefix + "1\" Target=\"" + first + "\"/>" + prefix + "2\" Target=\"" + second + "\"/></Relationships>";
    }

    private static Map<String, String> types(String path, String type) {
        Map<String, String> parts = new LinkedHashMap<>();
        parts.put("[Content_Types].xml", "<Types xmlns=\"" + NS + "package/2006/content-types\">"
                + "<Override PartName=\"/" + path + "\" ContentType=\"application/vnd.openxmlformats-officedocument."
                + type + ".main+xml\"/></Types>");
        return parts;
    }

    private static byte[] archive(Map<String, String> parts) throws IOException {
        var bytes = new ByteArrayOutputStream();
        try (var archive = new ZipOutputStream(bytes)) {
            for (var part : parts.entrySet()) {
                archive.putNextEntry(new ZipEntry(part.getKey()));
                archive.write(part.getValue().getBytes(StandardCharsets.UTF_8));
                archive.closeEntry();
            }
        }
        return bytes.toByteArray();
    }
}
