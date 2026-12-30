package com.industrialai.kb.report;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/**
 * 使用临时文件和合成日志验证离线报告。
 *
 * <p>从命令参数到最终文件整体检查，确保不认识的输入不会进入报告或错误提示。
 */
class AccessReportCommandTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String TRACE = "e10ab12f-85dd-4b18-bc07-d00e22df54c2";
    private static final String MARKER = "synthetic-private-marker";
    private static final String ASK = line("2026-12-30T12:00:00.001+08:00", "ASK_QUESTION", "OK", TRACE, 120);

    @TempDir
    Path directory;

    @Test
    void windowsGbkStartupLinesDoNotDiscardAsciiEvents() throws IOException {
        String corrupted = ASK.replace("nio-8080-exec-1", "非默认线程名");
        Files.writeString(input(), "服务启动测试\r\n" + corrupted + "\r\n" + ASK, Charset.forName("GBK"));
        var report = report();
        assertThat(report.required("ignoredLines").intValue()).isEqualTo(2);
        assertThat(report.required("items")).hasSize(1);
        assertThat(report.requiredAt("/items/0/traceId").textValue()).isEqualTo(TRACE);
    }

    @Test
    void keepsFirstEventWhenPowerShellWritesUtf8WithBom() throws IOException {
        Files.writeString(input(), "\uFEFF" + ASK + "\r\n");
        assertThat(report().required("validEntries").intValue()).isOne();
    }

    @Test
    void groupsDecisionsAndSortsDifferentOffsetsByInstant() throws IOException {
        Files.write(input(), List.of(ASK,
                line("2026-12-30T04:00:00.003Z", "ASK_QUESTION", "UPSTREAM_TIMEOUT", UUID.randomUUID().toString(), 5100),
                line("2026-12-30T04:00:00.002Z", "LIST_SPACES", "UNAUTHENTICATED", UUID.randomUUID().toString(), 0)));
        var report = report();
        assertThat(report.required("service").textValue()).isEqualTo("kb-bff");
        assertThat(report.required("validEntries").intValue()).isEqualTo(3);
        assertThat(report.required("ignoredLines").intValue()).isZero();
        var summary = report.required("summary");
        assertThat(summary.required("total").intValue()).isEqualTo(3);
        assertThat(summary.required("success").intValue()).isOne();
        assertThat(summary.required("clientErrors").intValue()).isOne();
        assertThat(summary.required("serverErrors").intValue()).isOne();
        assertThat(report.requiredAt("/byOperation/ASK_QUESTION/total").intValue()).isEqualTo(2);
        assertThat(report.requiredAt("/byOperation/LIST_SPACES/clientErrors").intValue()).isOne();
        assertThat(report.requiredAt("/byDecision/UPSTREAM_TIMEOUT").intValue()).isOne();
        assertThat(report.requiredAt("/byDecision/OK").intValue()).isOne();
        assertThat(report.required("items")).extracting(item -> item.required("status").intValue())
                .containsExactly(504, 401, 201);
        assertThat(report.requiredAt("/items/2/traceId").textValue()).isEqualTo(TRACE);
    }

    @Test
    void nearestRankP95ExcludesOneOutlierInTwenty() throws IOException {
        var lines = new ArrayList<String>();
        for (int ms = 20; ms >= 1; ms--) {
            lines.add(line("2026-12-30T04:00:00.000Z", "GET_SPACE", "OK", UUID.randomUUID().toString(),
                    ms == 20 ? 7000 : ms));
        }
        Files.write(input(), lines);
        var report = report();
        assertThat(report.requiredAt("/summary/p95Ms").intValue()).isEqualTo(19);
        assertThat(report.requiredAt("/byOperation/GET_SPACE/p95Ms").intValue()).isEqualTo(19);
        assertThat(report.requiredAt("/summary/maxMs").intValue()).isEqualTo(7000);
    }

    @Test
    void combinesFiltersBeforeStatisticsAndIncludesTheMinimum() throws IOException {
        Files.write(input(), List.of(ASK, ASK.replace("120", "119"), ASK.replace("ASK_QUESTION", "GET_SPACE"),
                ASK.replace("decision=OK", "decision=FORBIDDEN"), ASK.replace(TRACE, UUID.randomUUID().toString())));
        var report = report("--operation=ASK_QUESTION", "--decision=OK", "--trace-id=" + TRACE, "--min-ms=120");
        assertThat(report.required("validEntries").intValue()).isEqualTo(5);
        assertThat(report.required("ignoredLines").intValue()).isZero();
        assertThat(report.requiredAt("/summary/total").intValue()).isOne();
        assertThat(report.required("items")).hasSize(1);
        assertThat(report.requiredAt("/items/0/elapsedMs").intValue()).isEqualTo(120);
        assertThat(report.required("byDecision").has("FORBIDDEN")).isFalse();
    }

    @Test
    void emptySelectionDoesNotInventZeroLatency() throws IOException {
        Files.writeString(input(), ASK);
        var report = report("--min-ms=121");
        assertThat(report.required("items")).isEmpty();
        assertThat(report.requiredAt("/summary/total").intValue()).isZero();
        assertThat(report.requiredAt("/summary/p95Ms").isNull()).isTrue();
        assertThat(report.requiredAt("/summary/maxMs").isNull()).isTrue();
    }

    @Test
    void skipsInvalidLinesAndNeverEmbedsRawContent() throws IOException {
        Files.write(input(), List.of(ASK, "unrelated " + MARKER, ASK + " </script><script>" + MARKER,
                MARKER.repeat(1000) + ASK, ASK + MARKER.repeat(1000),
                ASK.replace("KbAccessLog", "OtherLogger"), ASK.replace("ASK_QUESTION", "UNKNOWN"),
                ASK.replace("decision=OK", "decision=UNKNOWN"), ASK.replace(TRACE, "1-1-1-1-1"),
                ASK.replace("2026-12-30", "2026-02-30"), ASK.replace("elapsedMs=120", "elapsedMs=-1")));
        var report = report();
        assertThat(report.required("ignoredLines").intValue()).isEqualTo(10);
        assertThat(report.required("items")).hasSize(1);
        assertThat(report.toString()).doesNotContain(MARKER, "KbAccessLog");
        var html = directory.resolve("report.html");
        assertThat(run(html)).isZero();
        assertThat(Files.readString(html)).contains(TRACE).doesNotContain(MARKER, "KbAccessLog", ASK,
                "src=\"https://", "href=\"https://");
    }

    @Test
    void refusesPartialReportAndAppliesFiltersBeforeTheLimit() throws IOException {
        Files.writeString(input(), (ASK + "\n").repeat(20_000) + ASK.replace("decision=OK", "decision=FORBIDDEN"));
        Path output = directory.resolve("report.json");
        assertThat(run(output)).isOne();
        assertThat(output).doesNotExist();
        var report = report("--decision=FORBIDDEN");
        assertThat(report.required("validEntries").intValue()).isEqualTo(20_001);
        assertThat(report.requiredAt("/summary/total").intValue()).isOne();
    }

    @Test
    void duplicateOptionsAreNotInterpretedAsOverwrites() throws IOException {
        Files.writeString(input(), ASK);
        var output = directory.resolve("report.json");
        assertThat(run(output, "--decision=OK", "--decision=FORBIDDEN")).isEqualTo(2);
        assertThat(output).doesNotExist();
    }

    @ParameterizedTest
    @ValueSource(strings = {"--operation=UNKNOWN", "--decision=UNKNOWN", "--trace-id=1-1-1-1-1",
            "--min-ms=-1", "--min-ms=1.2", "--unrecognized=" + MARKER})
    void invalidArgumentsProduceNoFile(String option) throws IOException {
        Files.writeString(input(), ASK);
        var output = directory.resolve("report.json");
        assertThat(run(output, option)).isEqualTo(2);
        assertThat(output).doesNotExist();
    }

    @Test
    void rejectsMissingOrUnrecognizedInputAndPreservesExistingOutput() throws IOException {
        var output = directory.resolve("report.html");
        assertThat(run(output)).isOne();
        Files.writeString(input(), MARKER);
        assertThat(run(output)).isOne();
        assertThat(output).doesNotExist();
        Files.writeString(input(), ASK);
        Files.writeString(output, MARKER);
        assertThat(run(output)).isOne();
        assertThat(Files.readString(output)).isEqualTo(MARKER);
    }

    private static String line(String time, String operation, String decision, String trace, int elapsedMs) {
        return time + "  INFO 1234 --- [nio-8080-exec-1] c.i.kb.knowledge.controller.KbAccessLog  : "
                + "service=kb-bff operation=" + operation + " decision=" + decision
                + " traceId=" + trace + " elapsedMs=" + elapsedMs;
    }

    private Path input() {
        return directory.resolve("input.log");
    }

    private JsonNode report(String... filters) throws IOException {
        var output = directory.resolve("report.json");
        assertThat(run(output, filters)).isZero();
        return JSON.readTree(output.toFile());
    }

    private int run(Path output, String... filters) {
        var args = new ArrayList<>(List.of(input().toString(), output.toString()));
        args.addAll(List.of(filters));
        var errors = new ByteArrayOutputStream();
        try (var stream = new PrintStream(errors, true, StandardCharsets.UTF_8)) {
            int result = AccessReportCommand.run(args.toArray(String[]::new), stream);
            assertThat(errors.toString(StandardCharsets.UTF_8)).doesNotContain(MARKER);
            return result;
        }
    }
}
