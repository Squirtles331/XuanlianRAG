package com.industrialai.kb.report;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.Reader;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;
import java.util.function.Predicate;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;

/**
 * 将本机 BFF 的固定格式操作日志投影为可离线查看的快照。
 *
 * <p>不保留原行、进程号、线程或其他应用日志。聚合和明细使用同一组筛选后的记录。
 */
record AccessReport(String service, long validEntries, long ignoredLines, Summary summary,
        Map<KbOperation, Summary> byOperation, Map<String, Long> byDecision, List<Entry> items) {

    private static final int MAX_LINE = 1024;
    private static final int MAX_ITEMS = 20_000;
    private static final DateTimeFormatter UTC_MILLIS = new DateTimeFormatterBuilder().appendInstant(3).toFormatter();

    // 只识别本项目 Spring Boot 默认文件和无颜色控制台的完整事件。禁止在任意正文中搜索字段拼装报告。
    private static final Pattern EVENT = Pattern.compile(
            "(?<time>\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}\\.\\d{3}(?:Z|[+-]\\d{2}:\\d{2}))"
            + " +(?:INFO|ERROR) +[0-9]+ +--- +(?:\\[[a-zA-Z0-9_. :/-]{1,80}\\] +){1,3}"
            + "(?:com\\.industrialai|c\\.i)\\.kb\\.knowledge\\.controller\\.KbAccessLog +: "
            + "service=kb-bff operation=(?<operation>[A-Z_]+) decision=(?<decision>[A-Z_]+) "
            + "traceId=(?<trace>[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}) "
            + "elapsedMs=(?<elapsed>0|[1-9][0-9]{0,14})");

    record Entry(String time, KbOperation operation, String decision, int status, UUID traceId, long elapsedMs) {
    }

    /** 只允许向操作者展示固定、与原行无关的诊断。 */
    static final class InvalidLog extends IOException {
        private static final long serialVersionUID = 1L;

        private InvalidLog(String message) {
            super(message);
        }
    }

    record Summary(int total, int success, int clientErrors, int serverErrors, Long p95Ms, Long maxMs) {

        static Summary of(List<Entry> items) {
            int ok = 0;
            int clientErrors = 0;
            for (Entry entry : items) {
                if (entry.status() < 400) {
                    ok++;
                } else if (entry.status() < 500) {
                    clientErrors++;
                }
            }
            int count = items.size();
            long[] times = items.stream().mapToLong(Entry::elapsedMs).sorted().toArray();
            // 最近秩取向上取整后的第 95 百分位。没有观测时保留未知，不能把空集报告成零耗时。
            return new Summary(count, ok, clientErrors, count - ok - clientErrors,
                    count == 0 ? null : times[(95 * count - 1) / 100],
                    count == 0 ? null : times[count - 1]);
        }
    }

    /**
     * 按行读入并在存储前过滤，区分未识别到有效日志与筛选结果为空。
     *
     * <p>跳过超长行的剩余部分，防止截断后把带有额外字段的行当成合法事件。
     * 匹配量超限时拒绝生成局部统计，由操作者缩小范围后再运行。
     */
    static AccessReport read(Reader source, Predicate<Entry> matches) throws IOException {
        var reader = new BufferedReader(source);
        List<Entry> items = new ArrayList<>();
        long valid = 0;
        long ignored = 0;
        var line = new StringBuilder();
        int first = reader.read();
        // 仅文件起始位置允许 PowerShell 写入的 UTF-8 BOM。
        if (first == '\uFEFF') {
            first = reader.read();
        }
        for (int ch = first; ch != -1 || !line.isEmpty(); ch = reader.read()) {
            if (ch != '\n' && ch != -1) {
                if (line.length() <= MAX_LINE) {
                    line.append((char) ch);
                }
                continue;
            }
            if (!line.isEmpty() && line.charAt(line.length() - 1) == '\r') {
                line.setLength(line.length() - 1);
            }
            Entry entry = line.length() <= MAX_LINE ? parse(line) : null;
            line.setLength(0);
            if (entry == null) {
                ignored++;
                continue;
            }
            valid++;
            if (matches.test(entry)) {
                if (items.size() == MAX_ITEMS) {
                    throw new InvalidLog("匹配记录超过 20000 条，请缩小筛选范围或按日志文件分批生成。");
                }
                items.add(entry);
            }
        }
        if (valid == 0) {
            throw new InvalidLog("未识别到操作记录，请检查是否使用了本机 BFF 默认的无色日志格式。");
        }
        items.sort(Comparator.comparing(Entry::time).reversed());
        var operations = items.stream().collect(Collectors.groupingBy(Entry::operation, TreeMap::new,
                Collectors.collectingAndThen(Collectors.toList(), Summary::of)));
        var decisions = items.stream().collect(Collectors.groupingBy(Entry::decision, TreeMap::new, Collectors.counting()));
        return new AccessReport("kb-bff", valid, ignored, Summary.of(items), operations, decisions, items);
    }

    private static Entry parse(CharSequence line) {
        var match = EVENT.matcher(line);
        if (!match.matches()) {
            return null;
        }
        try {
            var operation = KbOperation.valueOf(match.group("operation"));
            String decision = match.group("decision");
            int status = decision.equals("OK") ? operation.successStatus : KbFailure.Code.valueOf(decision).status;
            String time = UTC_MILLIS.format(OffsetDateTime.parse(match.group("time")));
            return new Entry(time, operation, decision, status, UUID.fromString(match.group("trace")),
                    Long.parseLong(match.group("elapsed")));
        } catch (IllegalArgumentException | DateTimeParseException malformed) {
            // 未知操作、未知决定和无效时间均不进入统计，也不输出携带原行的异常。
            return null;
        }
    }
}
