"""WP-040 父子文字窗口的证据覆盖与边界合同。

使用虚构的设备编号、条款和数值，在起止切点分别验证字面完整性。
不连接模型服务，不调用词表或收集客户资料。
"""

from itertools import pairwise

import pytest

from industrial_ai.contracts.document import Block, Kind
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.planning import Group, Strategy, Window, count, render
from industrial_ai.knowledge.chunking.text import text_groups

pytestmark = pytest.mark.contract


def _block(
    value: str, order: int = 1, kind: Kind = "paragraph", titles: tuple[str, ...] = ()
) -> Block:
    """构造带非连续物理定位的合成块。

    起始行号故意与顺序号不同，确保切片只引用已登记的顺序号。
    """
    return Block(
        order=order,
        kind=kind,
        text=value,
        headings=titles,
        line=order + 2,
        locator=f"line:{order + 2}",
    )


def _group(blocks: tuple[Block, ...], strategy: Strategy | None = None) -> list[Group]:
    """构建文字窗口并核对取消检查点已启用。

    生产检查点可抛出错误，此处只收集调用次数。
    """
    checks = []
    groups = list(text_groups(blocks, strategy or Strategy(), lambda: checks.append(1)))
    assert len(checks) > len(groups)
    return groups


def _coverage(blocks: tuple[Block, ...], groups: list[Group]) -> None:
    """逐字符核验所有原始文字均有子块和父块覆盖。

    即使原文含重复句子，也按字段位置比较，不以简单字符串包含判断归属。
    """
    by_order = {b.order: b for b in blocks}
    ends = {b.order: 0 for b in blocks}
    last_order = 0
    for group in groups:
        parent = group.parent
        text = render(parent, by_order)
        assert text.strip() and count(text) == len(text.encode())
        fields = {p.order: p for p in parent.parts}
        assert len(fields) == len(parent.parts)
        assert group.children and list(fields) == sorted(fields)
        reached = {p.order: p.start for p in parent.parts}
        for child in group.children:
            assert render(child, by_order) in text
            for index, piece in enumerate(child.parts):
                assert piece.separator == ("\n" if index else "")
                ref = fields[piece.order]
                assert ref.end is not None and piece.end is not None
                assert ref.start <= piece.start <= reached[piece.order]
                assert piece.start < piece.end <= ref.end
                reached[piece.order] = max(reached[piece.order], piece.end)
        for part in parent.parts:
            assert part.cell is None and part.end is not None
            assert reached[part.order] == part.end
            assert part.start <= ends[part.order]
            assert part.start < part.end <= len(by_order[part.order].text)
            ends[part.order] = max(ends[part.order], part.end)
        assert parent.parts[-1].order >= last_order
        last_order = parent.parts[-1].order
    assert ends == {b.order: len(b.text) for b in blocks}


def test_tc040_title_path_code_and_clause_boundaries() -> None:
    """TC-040-POS 标题、路径、条款与代码按独立章节划分。

    同路径的短段落及列表共用一个父块，代码缩进、换行和空行保持字面。
    """
    title = ("设备管理",)
    blocks = (
        _block("设备管理", 1, "heading", title),
        _block("正文", 3, titles=title),
        _block("（一）定期检查", 5, "list", title),
        _block("第一百零二条之三 生效日期", 8, titles=title),
        _block("2026年5月8日", 9, titles=title),
        _block("  压力 = -1.25\n\n\t温度 = 30\n", 10, "code", title),
        _block("适用范围说明", 13, titles=title),
        _block("不同标题路径", 14, titles=("附录",)),
        _block("附录乙", 15, "heading", ("附录",)),
    )
    groups = _group(blocks)
    assert [[p.order for p in g.parent.parts] for g in groups] == [
        [1, 3, 5],
        [8, 9],
        [10],
        [13],
        [14],
        [15],
    ]
    assert all(g.children == (g.parent,) for g in groups)
    assert (
        render(groups[0].parent, {b.order: b for b in blocks}) == "设备管理\n正文\n（一）定期检查"
    )
    assert render(groups[2].parent, {10: blocks[5]}) == blocks[5].text
    _coverage(blocks, groups)


@pytest.mark.parametrize("percent", [10, 12, 15])
@pytest.mark.parametrize("letter", ["甲", "A", "🛠"])
def test_tc040_long_continuous_text_exact_count_and_overlap(letter: str, percent: int) -> None:
    """M14-FUNC 长连续文字可切分，不会按字节截断多字节字符。

    计量时校验实际重叠率与目标的误差至多一个字符，父窗口和子窗口分别检查。
    """
    policy = Strategy(parent_tokens=1200, child_tokens=400, overlap_percent=percent)
    blocks = (_block(letter * 5200, 17),)
    groups = _group(blocks, policy)
    assert len(groups) > 3 and groups == _group(blocks, policy)
    _coverage(blocks, groups)

    def verify(windows: tuple[Window, ...], limit: int) -> None:
        """对相邻窗口检查推进和预算内的真实重叠。

        最后一个窗口允许不足候选长度。
        """
        size = count(letter)
        assert all(count(render(w, {17: blocks[0]})) <= limit for w in windows)
        for a, b in pairwise(windows):
            left, right = a.parts[0], b.parts[0]
            assert left.end is not None and right.end is not None
            assert left.start < right.start < left.end < right.end
            actual = (left.end - right.start) * size
            target = (left.end - left.start) * size * percent / 100
            assert 0 <= target - actual < size

    verify(tuple(g.parent for g in groups), policy.parent_tokens)
    for g in groups:
        verify(g.children, policy.child_tokens)


@pytest.mark.parametrize(
    "atom",
    [
        "第壹佰贰拾叁条之二",
        "（二十一）",
        "2026年12月31日",
        "2026-09-21",
        "3.4.5.67",
        "-001,203.40%",
        "−0.50 千克",
        "1.23e-9 MPa",
        "AX-007/B05",
        "v2.13.0-rc1",
        "GB/T 1234.56-2025",
        "1.50 立方米/小时",
        "Φ12×35mm",
        "100 kW·h",
        "−2.0 ℃",
        "－１０．５０％",
        "±2.50%",
        "15.20 万元",
        "10±0.25 mm",
        "≤100 kPa",
        "≥25.01℃",
        "≤ 100 kPa",
        "10 ± 0.25 mm",
        "AX‑007/B05",
    ],
)
def test_m14_literal_survives_candidate_cuts(atom: str) -> None:
    """M14-EDGE 分别令父、子切点落在编号、单位或数值内部。

    不允许尾部重叠从不可分词中间重新开始，即使其他窗口包含完整原值。
    """
    strategy = Strategy(parent_tokens=800, child_tokens=250)
    for width in (234, 240, 243, 246, 249, 789, 792, 795, 798):
        prefix = "甲" * (width // 3)
        blocks = (_block(prefix + atom + "乙" * 490),)
        groups = _group(blocks, strategy)
        _coverage(blocks, groups)
        for g in groups:
            for window in (g.parent, *g.children):
                for piece in window.parts:
                    assert piece.end is not None
                    for bound in (piece.start, piece.end):
                        assert not len(prefix) < bound < len(prefix) + len(atom)


def test_tc040_next_identifier_must_not_lose_prefix() -> None:
    """TC-040-NEG 相邻型号不能把下一个型号的开头误解为上一项的单位。

    验证分割位置只能落在相邻型号的分隔空白处。
    """
    prefix = "甲" * 80
    value = "MV-001 BB-2020"
    groups = _group((_block(prefix + value + "后文" * 280),), Strategy(child_tokens=250))
    lo = len(prefix) + len("MV-001 ")
    for g in groups:
        for child in g.children:
            for part in child.parts:
                assert part.end is not None
                assert not lo < part.end < len(prefix) + len(value)


def test_m14_short_paragraphs_and_multi_block_child() -> None:
    """大量短段落不会漏字、拼接无分隔文字或将展示换行算入原件。

    逐项校验标题未变化时的跨段预算，涵盖只有一个字的短段落和多字节符号。
    """
    blocks = tuple(_block("甲" * (1 + i % 5), order=2 * i + 2) for i in range(980))
    strategy = Strategy(parent_tokens=800, child_tokens=250)
    groups = _group(blocks, strategy)
    _coverage(blocks, groups)
    by_order = {b.order: b for b in blocks}
    for group in groups:
        assert count(render(group.parent, by_order)) <= strategy.parent_tokens
        assert all(count(render(c, by_order)) <= strategy.child_tokens for c in group.children)


def test_m14_code_preserves_lines_and_indentation() -> None:
    """代码在预算允许时优先保持整行，保留全部原始缩进和换行。

    同一短行中间含有空格和标点，确认结束位置优先落在完整行后。
    """
    line = "  read_value('MV-001', 12.56)\r\n"
    block = _block(line * 128, kind="code")
    groups = _group((block,))
    _coverage((block,), groups)
    for group in groups:
        for window in (group.parent, *group.children):
            part = window.parts[0]
            assert part.end is not None
            assert block.text[part.start :].startswith("  read_value")
            assert block.text[: part.end].endswith("\r\n")


def test_oversize_numeric_atom_has_a_bounded_window() -> None:
    """M14-EDGE 超候选长度的编号独立成片，不把前文或尾文挤入超长片。

    硬上限内保留不可拆原子，硬上限外用可诊断错误拒绝。
    """
    value = "A-" + "8" * 8190
    blocks = (_block("引言" + value + "附录"),)
    groups = _group(blocks)
    _coverage(blocks, groups)
    assert [render(g.parent, {1: blocks[0]}) for g in groups] == ["引言", value, "附录"]
    assert groups[1].children == (groups[1].parent,)
    with pytest.raises(DomainError) as exc:
        _group((_block(value + "9"),))
    assert exc.value.code == ErrorCode.DOC_LIMIT


@pytest.mark.parametrize(
    "items",
    [
        (),
        (_block("甲").model_copy(update={"text": "\t \n"}),),
        (_block("甲").model_copy(update={"kind": "table"}),),
    ],
)
def test_invalid_text_source_fails_closed(items: tuple[Block, ...]) -> None:
    """TC-040-NEG 空输入、空白及不适用的表格不能冒充正常文字片。

    模拟绕过合同构造的非法副本，规划器不得产生空成功。
    """
    with pytest.raises(DomainError) as exc:
        _group(items)
    assert exc.value.code == ErrorCode.DOC_CORRUPT


def test_long_text_checks_cancellation_before_delivery() -> None:
    """切分超长文字时必须在产出首个窗口之前检查租约。

    拒绝沿调用栈原样返回，不能吞掉错误继续构建子块。
    """
    calls = 0

    def cancel() -> None:
        """模拟在长块内部遇到租约失效。

        保留明确错误码供上游判断是否可恢复。
        """
        nonlocal calls
        calls += 1
        if calls == 4:
            raise DomainError(ErrorCode.STALE_FENCE, "测试租约失效")

    with pytest.raises(DomainError) as exc:
        next(text_groups((_block("甲乙 丙丁 " * 8000),), Strategy(), cancel))
    assert calls == 4 and exc.value.code == ErrorCode.STALE_FENCE
