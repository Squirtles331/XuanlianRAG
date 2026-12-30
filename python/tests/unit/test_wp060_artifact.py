"""对合成成果字节进行真实解析。

覆盖中文、表格、编号、重放及草稿标记。
"""

from io import BytesIO
from uuid import uuid4
from xml.etree import ElementTree as xml
from zipfile import ZipFile

import pytest
from tests.unit.test_wp059_review import approved_input

from industrial_ai.engines.artifact.render import render
from industrial_ai.engines.writing.material import MaterialIR

pytestmark = pytest.mark.unit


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
