"""保留物理行号和表格坐标的纯文本解析。

入口已核验原件和扫描回执。这里只将文本作为数据读取，不执行公式、代码、
模板或链接。识别结果不覆盖原件，数字、单位、符号和前导零不做类型转换。
"""

import csv
import io
import re
from codecs import BOM_UTF8
from collections.abc import Iterator
from itertools import islice

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.parser.contracts import MAX_CELLS, Builder, Kind, TableCell

_DELIMITERS = ",;\t|"
_MAX_PHYSICAL_LINES = 100_000
_MAX_TEXT = 65_536
_BREAK = re.compile(r"\r\n?|\n")
_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]")
_NUMBER = "零〇一二三四五六七八九十百千万两"
_SECTION = re.compile(rf"^第[{_NUMBER}0-9]{{1,12}}([编篇章节条])")
_LEVEL = {"编": 1, "篇": 1, "章": 2, "节": 3, "条": 4}
_CHINESE = re.compile(rf"^[{_NUMBER}]{{1,8}}、[ \t]*\S")
_SUBSECTION = re.compile(rf"^[（(][{_NUMBER}]{{1,8}}[）)]")
_DECIMAL = re.compile(r"^([1-9]\d{0,2}(?:\.\d{1,3}){0,7})(、[ \t]*|[.．]?[ \t]+)(\S.*)")
_UNIT = re.compile(r"[km]?[Ww][hH]?|[cmk]?m[²³]?|kg|[gtJ%％℃]|千?克|吨|元|万元")
_ATX = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+)")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*")
_FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)")
_LIST = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\S")
_RULE = re.compile(r":?-+:?")


def _line_breaks(value: str) -> int:
    """计算物理行尾数。

    CRLF 只计一次。Unicode 分隔符仍属于字段或段落内容。
    """
    return value.count("\r") + value.count("\n") - value.count("\r\n")


def _decode(data: bytes, out: Builder) -> str:
    """与上传白名单一致地解码 UTF-8，单独记录是否存在字节序标记。

    禁止用替换字符修补损坏的字节，也不能猜测编码后悄悄改变证据。
    """
    out.encoding = "utf-8-sig" if data.startswith(BOM_UTF8) else "utf-8"
    try:
        value = data.decode(out.encoding)
    except UnicodeDecodeError:
        raise DomainError(ErrorCode.DOC_CORRUPT, "无法按登记编码读取文本") from None
    if not value.strip() or _INVALID.search(value):
        raise DomainError(ErrorCode.DOC_CORRUPT, "文本为空或包含无效字符")
    # 尽早限制换行密集的输入，避免一次切分出数百万空字符串。
    # CRLF 是一个物理行尾，其他 Unicode 分隔符仍属于原单元格或段落内容。
    if _line_breaks(value) + int(not value.endswith(("\r", "\n"))) > _MAX_PHYSICAL_LINES:
        raise DomainError(ErrorCode.DOC_LIMIT, "文本物理行数超限")
    return value


class _Table:
    """按来源生成稳定行列锚点，保留字段原值和物理起止行。

    使用逻辑行而不是物理行计算表内坐标。带引号的跨行 CSV 字段仍属于同一记录。
    """

    def __init__(self, key: str, start: int) -> None:
        """绑定同一张表的标识和起始行。

        每张表单独保存表头，避免后续表格错误引用前一张表。
        """
        self.key = key
        self.start = start
        self.end = start
        self.rows = 0
        self.width = 0
        self.irregular: int | None = None
        self.cells: list[TableCell] = []

    def append(self, values: list[str], line: int, end_line: int) -> None:
        """按列追加一条记录，超出表头宽度的列不制造表头。

        绝不把缺列补成零或截去多出的字段。列宽不齐由调用者携带警告输出。
        """
        if len(self.cells) + len(values) > MAX_CELLS:
            raise DomainError(ErrorCode.DOC_LIMIT, "表格单元格数量超限")
        self.rows += 1
        self.end = end_line
        if self.rows == 1:
            self.width = len(values)
        elif self.width != len(values) and self.irregular is None:
            self.irregular = line
        # 引号中的换行只扩展当前单元格的位置。前后字段分别引用实际所在行，
        # 避免将整条记录的行范围误报为每一格的来源。
        for column, value in enumerate(values, 1):
            if len(value) > _MAX_TEXT:
                raise DomainError(ErrorCode.DOC_LIMIT, "表格字段长度超限")
            anchor = None
            if self.rows > 1 and column <= self.width:
                anchor = self.cells[column - 1].locator
            last = line + _line_breaks(value)
            self.cells.append(
                TableCell(
                    row=self.rows,
                    column=column,
                    locator=f"{self.key}:r{self.rows}:c{column}",
                    header=self.rows == 1,
                    header_ref=anchor,
                    text=value,
                    line=line,
                    end_line=last,
                )
            )
            line = last

    def emit(self, out: Builder, headings: tuple[str, ...] = ()) -> None:
        """仅提交有内容的表格，记录精确行号供质检定位。

        列数异常只记录第一次发生的位置，警告始终不含字段值。
        """
        if not any(cell.text.strip() for cell in self.cells):
            raise DomainError(ErrorCode.DOC_CORRUPT, "空表格没有可用内容")
        if self.irregular is not None:
            out.warn("TABLE_WIDTH_MISMATCH", f"line:{self.irregular}")
        out.add(
            "table",
            locator=self.key,
            line=self.start,
            end_line=self.end,
            table_id=self.key,
            cells=tuple(self.cells),
            headings=headings,
        )


def _records(text: str, delimiter: str) -> Iterator[tuple[int, int, list[str]]]:
    """按标准双引号及成对双引号规则解析记录，保留引号内的原始换行。

    读取器累计消耗的物理行数决定下一记录的起点。空白行跳过后仍参与定位。
    """
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    previous = 0
    for values in reader:
        line = previous + 1
        previous = reader.line_num
        if values:
            yield line, previous, values


def _delimiter(text: str, out: Builder) -> str:
    """比较候选方言在前若干逻辑记录中的列宽稳定性。

    不对引号内的逗号或换行做字符串计数。存在多个等价解释时使用固定优先级，
    并发出警告供抽样检查。只有单列时默认使用逗号，原内容仍然保留。
    """
    scores: dict[str, tuple[bool, int]] = {}
    failed: list[str] = []
    for delimiter in _DELIMITERS:
        out.check()
        try:
            widths = [len(values) for _, _, values in islice(_records(text, delimiter), 16)]
        except csv.Error:
            failed.append(delimiter)
            continue
        if widths and widths[0] > 1:
            scores[delimiter] = len(set(widths)) == 1, widths.count(widths[0])
    if not scores:
        # 有可能是原本多列的表格在引号内提前结束，不得用错误的方言
        # 将整个文件降为单列并报告成功。让正式读取器给出准确错误分类。
        if failed:
            return failed[0]
        out.warn("CSV_DIALECT_DEFAULTED", "line:1")
        return ","
    selected = max(scores, key=scores.__getitem__)
    if list(scores.values()).count(scores[selected]) > 1:
        out.warn("CSV_DIALECT_AMBIGUOUS", "line:1")
    return selected


def parse_csv(data: bytes, out: Builder) -> None:
    """解析 UTF-8 CSV 以及使用分号、制表符或竖线分隔的变体。

    支持首行显式分隔符声明。首条非空记录作为候选表头并标记假设，
    即使只有数据没有表头也不会丢弃任何一条非空记录。
    """
    text = _decode(data, out)
    offset = 0
    if text[:4].lower() == "sep=":
        if len(text) < 6 or text[4] not in _DELIMITERS or not _BREAK.match(text, 5):
            raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不支持该分隔符声明")
        out.delimiter = text[4]
        text = _BREAK.split(text, maxsplit=1)[1]
        offset = 1
    else:
        out.delimiter = _delimiter(text, out)
    table: _Table | None = None
    try:
        for start, end, fields in _records(text, out.delimiter):
            out.check()
            if table is None:
                table = _Table("csv:1", start + offset)
                out.warn("CSV_HEADER_ASSUMED", f"line:{table.start}")
            table.append(fields, start + offset, end + offset)
    except csv.Error as exc:
        # csv 模块还有进程级字段限额，不修改该全局配置以免影响其他任务。
        # 只用于分类，不把库的底层异常或字段值作为业务错误返回。
        code = ErrorCode.DOC_LIMIT if "field larger" in str(exc) else ErrorCode.DOC_CORRUPT
        raise DomainError(code, "表格字段超限或引号格式无效") from None
    if table is None:
        raise DomainError(ErrorCode.DOC_CORRUPT, "没有可用记录")
    table.emit(out)


def _title_level(title: str) -> int | None:
    """识别纯文本中具有编号的章节。

    采用明确的中文章节标记和数字层级。普通无分隔数字不视为标题。
    """
    if chapter := _SECTION.match(title):
        return _LEVEL[chapter[1]]
    if _CHINESE.match(title):
        return 5
    if _SUBSECTION.match(title):
        return 6
    if decimal := _DECIMAL.match(title):
        # 纯数字后加空格也常表示年份、设备号或数量。缺少标点或层级时
        # 不据此重置整篇标题路径，疑似小数加独立计量单位也保持正文。
        depth = decimal[1].count(".")
        if decimal[2].strip() or (depth and not _UNIT.fullmatch(decimal[3])):
            return 7 + depth
    return None


def _headings(stack: dict[int, str], level: int, title: str) -> tuple[str, ...]:
    """同级标题替换前一标题，新的上级标题关闭此前的下级范围。

    中间层级缺失时不填造章节，路径顺序由原文中实际出现的级别决定。
    """
    for key in tuple(stack):
        if key >= level:
            del stack[key]
    stack[level] = title
    return tuple(stack.values())


def parse_txt(data: bytes, out: Builder) -> None:
    """将纯文本行转换成具备章节路径和原始行号的段落。

    文字保留原始空白和数值。空行只参与物理位置计数。
    """
    stack: dict[int, str] = {}
    for line, raw in enumerate(_BREAK.split(_decode(data, out)), 1):
        out.check()
        if not raw.strip():
            continue
        level = _title_level(raw.strip())
        if level is not None:
            _headings(stack, level, raw.strip())
        out.add(
            "heading" if level is not None else "paragraph",
            raw,
            headings=tuple(stack.values()),
            locator=f"line:{line}",
            line=line,
            end_line=line,
        )


def _columns(raw: str) -> list[str]:
    """分隔 Markdown 表行，处理转义竖线及可选边框。

    只解释分隔符所需的反斜线，保留其他行内标记，不执行任何渲染。
    """
    if "|" not in raw:
        return []
    raw = raw.strip()
    fields: list[str] = []
    start = 0
    # 只按实际分隔点切片，防止单行过长时逐字产生大量临时对象。
    # 奇数次反斜线表示转义，只有此处才移除一个标记。
    for match in re.finditer(r"\|", raw):
        index = match.start()
        back = index
        while back > start and raw[back - 1] == "\\":
            back -= 1
        if (index - back) % 2:
            continue
        if len(fields) > MAX_CELLS:
            raise DomainError(ErrorCode.DOC_LIMIT, "表格列数超限")
        fields.append(raw[start:index].strip().replace("\\|", "|"))
        start = index + 1
    if not fields:
        return []
    if not fields[0]:
        fields.pop(0)
    if start < len(raw):
        fields.append(raw[start:].strip().replace("\\|", "|"))
    return fields


def _md_table(lines: list[str], start: int, out: Builder, headings: tuple[str, ...]) -> int:
    """按表头和对齐分隔行识别 Markdown 表，返回下一个尚未消费的行。

    仅在列宽匹配时确认表头。正文中的竖线、标题和围栏代码不会自动变成表格。
    """
    header = _columns(lines[start])
    rules = _columns(lines[start + 1])
    if not header or len(header) != len(rules) or not all(_RULE.fullmatch(s) for s in rules):
        return start
    table = _Table(f"md:{start + 1}", start + 1)
    table.append(header, start + 1, start + 1)
    table.end = start + 2
    index = start + 2
    while index < len(lines):
        out.check()
        raw = lines[index]
        if _ATX.match(raw) or _FENCE.match(raw):
            break
        values = _columns(raw)
        if not values:
            break
        table.append(values, index + 1, index + 1)
        index += 1
    table.emit(out, headings)
    return index


def _code(
    lines: list[str], start: int, marker: str, out: Builder, headings: tuple[str, ...]
) -> int:
    """只把同种且长度足够的标记识别为代码块结尾。

    未闭合的围栏延伸至原件末尾并输出警告。代码体中的标题和表格语法均保持原样。
    """
    close = re.compile(rf" {{0,3}}{marker[0]}{{{len(marker)},}}[ \t]*")
    index = start + 1
    while index < len(lines) and not close.fullmatch(lines[index]):
        out.check()
        index += 1
    if index == len(lines):
        out.warn("MD_UNCLOSED_FENCE", f"line:{start + 1}")
    else:
        index += 1
    out.add(
        "code",
        "\n".join(lines[start:index]),
        locator=f"line:{start + 1}",
        line=start + 1,
        end_line=index,
        headings=headings,
    )
    return index


def parse_md(data: bytes, out: Builder) -> None:
    """按顺序提取 Markdown 标题、表格、列表、围栏代码及正文。

    单行标题支持井号和下划线两种形式，标题路径始终对应当时的章节。
    不访问链接，不解释 HTML，不执行代码。
    """
    lines = _BREAK.split(_decode(data, out))
    if not lines[-1]:
        lines.pop()
    stack: dict[int, str] = {}
    headings: tuple[str, ...] = ()
    index = 0
    while index < len(lines):
        out.check()
        raw = lines[index]
        start = index + 1
        index += 1
        if not raw.strip():
            continue
        if fence := _FENCE.match(raw):
            index = _code(lines, start - 1, fence[1], out, headings)
            continue
        kind: Kind = "list" if _LIST.match(raw) else "paragraph"
        if atx := _ATX.match(raw):
            # 仅删除前有空白的尾部井号。用单次倒序扫描避免在长空白上反复回溯。
            title = atx[2].strip()
            prefix = title.rstrip("#")
            if prefix.endswith((" ", "\t")):
                title = prefix.rstrip()
            if title:
                kind = "heading"
                headings = _headings(stack, len(atx[1]), title)
                raw = title
        elif index < len(lines) and (rule := _SETEXT.fullmatch(lines[index])):
            kind = "heading"
            headings = _headings(stack, 1 if rule[1][0] == "=" else 2, raw.strip())
            index += 1
        elif index < len(lines) and "|" in raw and "|" in lines[index]:
            end = _md_table(lines, start - 1, out, headings)
            if end != start - 1:
                index = end
                continue
        out.add(kind, raw, locator=f"line:{start}", line=start, end_line=index, headings=headings)
