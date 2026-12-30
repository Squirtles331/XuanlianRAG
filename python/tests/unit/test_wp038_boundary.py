"""WP-038 执行边界、定位和资源上限测试。

既直接校验反序列化，也通过独立 Python 进程验证真实取消、超时和不受信内容。
"""

import json
import math
from time import monotonic

import pytest
from pydantic import ValidationError
from tests.contract.test_wp038_pdf import sample_pdf

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.parser.contracts import (
    MAX_BLOCKS,
    MAX_CELLS,
    MAX_CHARS,
    MAX_PAGES,
    MAX_WARNINGS,
    Builder,
    PageRef,
    ParsedContent,
)
from industrial_ai.knowledge.parser.isolation import parse_isolated

pytestmark = [pytest.mark.unit, pytest.mark.security]


def _record(kind):
    """构造最简原始位置，随后每个样例只破坏相应约束。

    不依赖上层解析库恰好没有产生畸形内容。
    """
    block = dict(order=1, kind="paragraph", locator="loc", text="原文")
    data = dict(format=kind, pages=[], blocks=[block], warnings=[])
    if kind == "txt":
        block.update(line=1)
        data.update(encoding="utf-8")
    if kind == "pdf":
        block.update(page=1, bbox=(0, 0, 10, 10))
        data.update(pages=[dict(page=1, width=100, height=100)])
    if kind in ("xlsx", "csv"):
        header = dict(row=1, column=1, header=True, text="数量", locator="A1")
        cell = dict(row=2, column=1, text="1", locator="A2", header_ref="A1")
        block.update(kind="table", table_id="table", text="", cells=[header, cell])
        if kind == "csv":
            data.update(encoding="utf-8", delimiter=",")
            header.update(line=1)
            cell.update(line=2)
            block.update(line=1, end_line=2)
        else:
            block.update(sheet="表一")
    return data


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("txt", {"line": None}),
        ("txt", {"locator": " "}),
        ("txt", {"end_line": 0}),
        ("pdf", {"bbox": None}),
        ("pdf", {"page": 2}),
        ("pdf", {"bbox": (2, 0, 1, 20)}),
        ("docx", {"page": 200}),
        ("xlsx", {"sheet": None}),
        ("csv", {"line": None}),
        ("txt", {"order": 3}),
        ("txt", {"text": ""}),
        ("txt", {"kind": "table"}),
    ],
)
def test_position_integrity_after_transport(kind, changes):
    """拒绝无来源、越界或缺少格式必需定位的块。

    固定输入合同不允许页码、单元格与行号互相冒充。
    """
    data = _record(kind)
    ParsedContent.model_validate_json(json.dumps(data))
    data["blocks"][0].update(changes)
    with pytest.raises(ValidationError):
        ParsedContent.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    "changes",
    [
        {"column": 2},
        {"row": 1},
        {"locator": "A1"},
        {"header_ref": "missing"},
        {"line": None},
        {"page": 1},
        {"end_line": 1},
        {"line": 3},
    ],
)
def test_table_anchors_and_positions(changes):
    """表头必须指向同表真实原格，且数据行物理范围属于当前表。

    不能复用两个不同原格的同一编号或定位。
    """
    data = _record("csv")
    data["blocks"][0]["cells"][1].update(changes)
    with pytest.raises(ValidationError):
        ParsedContent.model_validate(data)


def test_limits_and_sampling():
    """确认协作期限、页数、表格、段落、警告和总字符均有限。

    超限不返回部分成功，汇总警告仍给出抽检依据。
    """
    out = Builder()
    for i in range(MAX_WARNINGS + 3):
        out.warn("REVIEW", str(i))
    assert len(out.warnings) == MAX_WARNINGS and out.warnings[-1].code == "WARNINGS_TRUNCATED"
    for i in range(MAX_PAGES):
        out.page(PageRef(page=i + 1, width=100, height=200))
    with pytest.raises(DomainError) as raised:
        out.page(PageRef(page=MAX_PAGES + 1, width=1, height=2))
    assert raised.value.code == ErrorCode.DOC_LIMIT
    for limit in ("_cells", "_chars"):
        over = Builder()
        setattr(over, limit, MAX_CELLS + 1 if limit == "_cells" else MAX_CHARS)
        with pytest.raises(DomainError) as raised:
            over.add("paragraph", "原文", locator="a")
        assert raised.value.code == ErrorCode.DOC_LIMIT
    out = Builder()
    with pytest.raises(DomainError) as raised:
        out.finish("txt")
    assert raised.value.code == ErrorCode.DOC_CORRUPT
    out._deadline = monotonic() - 1
    with pytest.raises(DomainError) as raised:
        out.check()
    assert raised.value.code == ErrorCode.DEADLINE_EXCEEDED
    out = Builder()
    for i in range(MAX_BLOCKS):
        out.add("paragraph", "1", line=i + 1, locator=str(i))
    with pytest.raises(DomainError) as raised:
        out.add("paragraph", "2", line=MAX_BLOCKS + 1, locator="end")
    assert raised.value.code == ErrorCode.DOC_LIMIT


@pytest.mark.parametrize(
    ("name", "data", "timeout", "code"),
    [
        ("a.txt", b"secret", 0.00001, ErrorCode.DEADLINE_EXCEEDED),
        ("b.txt", b"secret", math.inf, ErrorCode.DOC_LIMIT),
        ("c.txt", b"x" * (8 * 1024 * 1024 + 1), 15, ErrorCode.DOC_LIMIT),
        ("d.txt", b"\x80secret", 15, ErrorCode.DOC_CORRUPT),
        ("e.txt", b" ", 15, ErrorCode.DOC_CORRUPT),
        ("f." + "x" * 4700, b"secret", 15, ErrorCode.DOC_LIMIT),
        ("../secret.txt", b"x", 15, ErrorCode.DOC_UNSUPPORTED),
    ],
)
def test_real_isolated_input_rejections(name, data, timeout, code):
    """检查超时、文件大小、路径或字节损坏，禁止返回敏感参数。

    超时时必须回收实际子进程，其余工作仍可获得执行槽位。
    """
    with pytest.raises(DomainError) as failure:
        parse_isolated(name, "text/plain", data, timeout=timeout)
    assert failure.value.code == code and "secret" not in str(failure.value)


def test_cancelled_child_releases_slot():
    """在真实子进程启动后撤销任务，通过后续有效解析复核恢复能力。

    停止请求只使用调用方检查点，隔离进程不新建运行状态。
    """

    def run():
        """第一次是启动前检查，第二次已经进入通信循环。

        取消后错误应原样交回任务引擎。
        """
        count = 0

        def cancel():
            """模拟调用方发现租约失效。

            原件数据不得进入异常。
            """
            nonlocal count
            count += 1
            if count == 2:
                raise DomainError(ErrorCode.STALE_FENCE, "任务租约失效")

        with pytest.raises(DomainError) as exc:
            parse_isolated("test.pdf", "application/pdf", sample_pdf(), checkpoint=cancel)
        assert exc.value.code == ErrorCode.STALE_FENCE

    run()
    run()
    assert parse_isolated("data.txt", "text/plain", b"ok").blocks[0].text == "ok"
