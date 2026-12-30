"""文本和表格共用的切片计划、边界与计量方法。

窗口中的片段只保存块位置和偏移，组装阶段统一校验后才生成持久化身份。
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.contracts.document import Block, TableCell


class Strategy(BaseModel):
    """不可变的候选切片策略，调整参数会生成新的策略摘要。

    以 UTF-8 字节数作为字节级分词的保守上界。没有调用模型或下载词表。
    revision 是数据库中的策略合同版，boundary_revision 独立标识分段算法。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    revision: Literal["m14.1"] = "m14.1"
    count_method: Literal["utf8_bytes"] = "utf8_bytes"
    parent_tokens: int = Field(default=1200, strict=True, ge=800, le=1600)
    child_tokens: int = Field(default=400, strict=True, ge=250, le=500)
    overlap_percent: int = Field(default=12, strict=True, ge=10, le=15)
    hard_tokens: Literal[8192] = 8192
    boundary_revision: Literal[1, 2] = 2

    def storage_json(self) -> str:
        """按生成时的字段顺序计算幂等键并保存策略。

        初版策略没有边界版本字段。保留其原始序列化，才能按原键读取既有集合。
        """
        if self.boundary_revision == 1:
            return self.model_dump_json(exclude={"boundary_revision"})
        return self.model_dump_json()


@dataclass(frozen=True, slots=True)
class Part:
    """片段以清洗字段内的字符位置为准，右边界不包含在内。

    单元格序号从一开始。分隔符属于展示结构，不能算在原文位置范围内。
    """

    order: int
    start: int = 0
    end: int | None = None
    cell: int | None = None
    separator: str = ""
    repeated: bool = False


@dataclass(frozen=True, slots=True)
class Window:
    """一次组装的不可分割切片。

    重复表头及重叠正文同样纳入实际计量。
    """

    parts: tuple[Part, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Group:
    """一个父窗口及仅属于它的检索窗口。

    分组不携带身份或权限，持久化时统一绑定清洗版本。
    """

    parent: Window
    children: tuple[Window, ...]


def count(text: str) -> int:
    """按实际 UTF-8 字节保守计量文本。

    计量不包含将来模型请求的消息包装或指令开销。
    """
    return len(text.encode("utf-8"))


def cell_text(cell: TableCell) -> str:
    """读取原样表格值，禁止重新计算公式或把缺失缓存当零。

    缺失缓存的表达式以独立来源字段标识，不将公式冒充结果。
    """
    return cell.text or cell.cached or cell.formula or ""


def render(window: Window, blocks: Mapping[int, Block]) -> str:
    """从清洗视图直接提取片段，并在片段之间追加指定分隔符。

    渲染和计数共用此方法以消除重复表头和边界字符的计量差异。
    """
    pieces = []
    for part in window.parts:
        block = blocks[part.order]
        value = block.text if part.cell is None else cell_text(block.cells[part.cell - 1])
        pieces.append(part.separator + value[part.start : part.end])
    return "".join(pieces)
