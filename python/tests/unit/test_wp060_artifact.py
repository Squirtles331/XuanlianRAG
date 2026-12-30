"""对合成成果字节进行真实解析。

覆盖中文、表格、编号、重放及草稿标记。
"""

from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4
from xml.etree import ElementTree as xml
from zipfile import ZipFile

import pytest
from pydantic import ValidationError
from tests.unit.test_wp059_review import approved_input

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import ArtifactManifest
from industrial_ai.engines.artifact.render import MIME, render
from industrial_ai.engines.writing.material import MaterialIR

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("draft", [None, 0, "false"])
def test_render_requires_explicit_status(draft):
    """不得将空值或零误当成正式成果标记。

    渲染端只接受明确布尔值，不依赖语言真值转换。
    """
    with pytest.raises(DomainError) as exc:
        render(approved_input(uuid4()), "md", draft=draft)
    assert exc.value.code == ErrorCode.FLOW_INVALID


@pytest.mark.parametrize("fmt", ["docx", "md"])
def test_render_stable_and_safe(fmt):
    """同一输入反复生成的内容稳定。

    结果中的文本不能被渲染为外链或原生标签。
    """
    doc = approved_input(uuid4())
    source = doc.model_dump()
    source["outline"]["sections"][0]["title"] = "中文概况 <a> ![示例](https://example.invalid)"
    doc = MaterialIR.model_validate(source)
    draft = render(doc, fmt, draft=True)
    assert draft == render(doc, fmt, draft=True)
    formal = render(doc, fmt, draft=False)
    assert formal != draft
    if fmt == "md":
        md = draft.decode()
        assert "草稿" in md and "正式成果" in formal.decode() and "概况" in md
        assert "![" not in md and "<a>" not in md and "| --- |" in md
    else:
        with ZipFile(BytesIO(draft)) as package:
            assert not package.testzip()
            assert len(package.namelist()) == 3
            root = xml.fromstring(package.read("word/document.xml"))
            assert (
                xml.fromstring(package.read("_rels/.rels"))[0].get("Target") == "word/document.xml"
            )
            assert (
                xml.fromstring(package.read("[Content_Types].xml"))[-1].get("PartName")
                == "/word/document.xml"
            )
            assert len(root.findall(".//{*}tr")) == 3
            body = "".join(root.itertext())
            assert "草稿" in body and "1.1 合成值" in body and "中文概况 <a>" in body
            assert not root.findall(".//a")


@pytest.mark.parametrize("fmt", ["md", "docx"])
def test_render_rejects_hidden_direction_override(fmt: str) -> None:
    """不允许双向覆盖控制字符改变用户看到的标题顺序。

    正常的多语言文字仍按原文输出。
    """
    source = approved_input(uuid4()).model_dump()
    source["outline"]["sections"][0]["title"] = "标题\u202e反转文本"
    doc = MaterialIR.model_validate(source)
    with pytest.raises(DomainError) as exc:
        render(doc, fmt, draft=True)
    assert exc.value.code == ErrorCode.FLOW_INVALID


@pytest.mark.parametrize(
    "changes",
    [
        {"formal": "false"},
        {"format": "docx"},
        {"mime": "text/html"},
        {"content_hash": "missing"},
        {"size": 0},
        {"size": True},
    ],
)
def test_manifest_binds_format_and_integrity(changes) -> None:
    """媒体类型不得与实际声明格式漂移。

    元数据缺失、非法大小与隐式布尔转换都不能用于代理下载。
    """
    raw = dict(
        id=uuid4(),
        material_id=uuid4(),
        revision=1,
        format="md",
        formal=False,
        mime=MIME["md"],
        content_hash="a" * 64,
        size=42,
        created_at=datetime.now(UTC),
    )
    assert ArtifactManifest.model_validate(raw).size == 42
    with pytest.raises(ValidationError):
        ArtifactManifest.model_validate({**raw, **changes})
