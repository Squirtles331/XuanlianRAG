package com.industrialai.kb.report;

import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.function.Predicate;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;

/**
 * 本机操作日志查询入口。
 *
 * <p>独立于 Spring 生命周期，不启动 Web 服务，不加载凭据，不读取业务存储。
 */
public final class AccessReportCommand {

    private static final String USAGE = """
            用法：java -jar kb-bff-1.0.0.jar access-report <日志文件> <新文件.html|新文件.json>
                  [--operation=ASK_QUESTION] [--decision=OK] [--trace-id=UUID] [--min-ms=1000]
            筛选条件取交集，最多输出 20000 条。支持本机 BFF 的无色 UTF-8 日志和 GBK 日志中的 ASCII 操作行。
            """;

    private AccessReportCommand() {
    }

    /**
     * 创建一份新的本机报告。
     *
     * @param args 子命令后的参数
     * @param err 仅接收固定提示的诊断流
     * @return 成功为 0，读写或日志内容错误为 1，参数错误为 2
     */
    public static int run(String[] args, PrintStream err) {
        if (args.length == 1 && args[0].equals("--help")) {
            err.print(USAGE);
            return 0;
        }
        if (args.length < 2 || !(args[1].endsWith(".html") || args[1].endsWith(".json"))) {
            err.print(USAGE);
            return 2;
        }
        try {
            Path input = Path.of(args[0]);
            Path output = Path.of(args[1]);
            Predicate<AccessReport.Entry> matches = filters(Arrays.copyOfRange(args, 2, args.length));
            AccessReport report;
            // Windows 默认 GBK 文件可能含中文启动信息。解码失败只标记对应行，
            // 不让无关内容中断后续 ASCII 事件，也不猜测或转换业务字段。
            try (var reader = new InputStreamReader(Files.newInputStream(input), StandardCharsets.UTF_8)) {
                report = AccessReport.read(reader, matches);
            }
            String json = new ObjectMapper().writeValueAsString(report);
            String content = args[1].endsWith(".html") ? html(json) : json;
            // 原始日志和既有报告都不能被覆盖。由文件系统原子判定目标是否已存在。
            Files.writeString(output, content, StandardCharsets.UTF_8, StandardOpenOption.CREATE_NEW);
            return 0;
        } catch (IllegalArgumentException invalid) {
            err.print(USAGE);
            return 2;
        } catch (FileAlreadyExistsException exists) {
            err.println("输出文件已存在，请指定新文件。");
            return 1;
        } catch (AccessReport.InvalidLog invalid) {
            err.println(invalid.getMessage());
            return 1;
        } catch (IOException | SecurityException failed) {
            err.println("报告生成失败，请检查文件路径和读写权限。");
            return 1;
        }
    }

    private static Predicate<AccessReport.Entry> filters(String[] args) {
        Map<String, String> options = new HashMap<>();
        for (String arg : args) {
            int equals = arg.indexOf('=');
            if (equals <= 0 || equals == arg.length() - 1
                    || options.putIfAbsent(arg.substring(0, equals), arg.substring(equals + 1)) != null) {
                throw new IllegalArgumentException();
            }
        }
        String operation = options.remove("--operation");
        String decision = options.remove("--decision");
        String traceId = options.remove("--trace-id");
        String minimum = options.remove("--min-ms");
        if (!options.isEmpty() || (minimum != null && !minimum.matches("[0-9]{1,15}"))) {
            throw new IllegalArgumentException();
        }
        KbOperation selected = operation == null ? null : KbOperation.valueOf(operation);
        if (decision != null && !decision.equals("OK")) {
            KbFailure.Code.valueOf(decision);
        }
        UUID trace = traceId == null ? null : ProtocolJson.uuid(traceId);
        long threshold = minimum == null ? 0 : Long.parseLong(minimum);
        return entry -> (selected == null || selected == entry.operation())
                && (decision == null || decision.equals(entry.decision()))
                && (trace == null || trace.equals(entry.traceId()))
                && entry.elapsedMs() >= threshold;
    }

    private static String html(String json) throws IOException {
        try (var in = AccessReportCommand.class.getResourceAsStream("/reports/access.html")) {
            if (in == null) {
                throw new IOException("未找到离线报告模板");
            }
            // 数据块始终是 JSON，额外转义标签起始字符，避免后续增加字段时提前闭合 script。
            String template = new String(in.readAllBytes(), StandardCharsets.UTF_8);
            return template.replace("{{REPORT_DATA}}", json.replace("<", "\\u003c"));
        }
    }
}
