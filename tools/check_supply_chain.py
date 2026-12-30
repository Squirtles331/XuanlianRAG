"""从当前 uv 锁和已安装元数据生成依赖清单、许可证清单及公开包审计输入。

默认离线工作。审计结果由 CI 独立调用 pip-audit 后传入，检查覆盖完整性和漏洞。
"""

import argparse
import json
import re
import subprocess
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 仅识别当前依赖基线已出现的元数据名称。遇到新许可证应复核，
# 不能因许可证字段存在就推断其适用，也不将工具检查当成法律批准。
BASELINE = {
    "MIT",
    "MIT License",
    "BSD License",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "Apache Software License",
    "Apache-2.0",
    "MPL-2.0",
    "Mozilla Public License 2.0 (MPL 2.0)",
    "Python Software Foundation License",
    "PSF-2.0",
    "BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0",
    "Apache-2.0 OR BSD-2-Clause",
    "BSD License OR Apache Software License",
}


def _locked_packages(lock: dict) -> dict[str, str]:
    """筛选唯一公共索引的锁定依赖，逐包核查来源和全部发行文件的摘要。

    排除项目自身。发现私有索引、路径包、非固定版本或不安全的名称时立即拒绝，
    避免将 URL、额外选项或本地项目名称传入公开安全数据库。
    """
    pins = {}
    for package in lock["package"]:
        name, version = package["name"], package["version"]
        if name == "industrial-ai" and package["source"] == {"editable": "."}:
            continue
        if (
            package["source"] != {"registry": "https://pypi.org/simple"}
            or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
            or not re.fullmatch(r"[0-9][A-Za-z0-9.!+_-]*", version)
            or name in pins
        ):
            raise ValueError("锁文件存在未知来源、非固定或重复的公开依赖")
        files = list(package.get("wheels", []))
        if "sdist" in package:
            files.append(package["sdist"])
        if not files or any(
            not entry["url"].startswith("https://files.pythonhosted.org/")
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", entry.get("hash", ""))
            for entry in files
        ):
            raise ValueError(f"{name} 存在未核实的发行文件或摘要")
        pins[name] = version
    if not pins:
        raise ValueError("锁文件没有公开依赖")
    return pins


def _license(name: str, version: str) -> str:
    """优先读取标准许可表达式，兼容历史发行包的分类器和授权字段。

    完整清单包含 Windows 条件依赖，必须在装有全部锁定包的作业上执行。
    """
    dist = distribution(name)
    if dist.version != version:
        raise ValueError(f"{name} 实装版本与锁不一致")
    meta = dist.metadata
    classifiers = [
        item.rsplit(" :: ", 1)[-1]
        for item in meta.get_all("Classifier", [])
        if item.startswith("License :: OSI Approved ::")
    ]
    label = meta.get("License-Expression") or " OR ".join(classifiers) or meta.get("License")
    # ADR-S00-001 仅涉及原样使用的数据库驱动。M12 新增的传递依赖
    # cffi 单独核对发行包的 MIT No Attribution 文本，限定到已核验版本。
    approved_driver = name in {"psycopg", "psycopg-binary"} and label == "LGPL-3.0-only"
    # cryptography 的发行包包含可选用的两份许可证，分别与基线条款一致。
    reviewed = {
        ("cffi", "2.1.1", "MIT-0"),
        ("cryptography", "51.0.1", "Apache-2.0 OR BSD-3-Clause"),
    }
    if label not in BASELINE and not approved_driver and (name, version, label) not in reviewed:
        raise ValueError(f"{name} 的许可证缺失或超出已有基线，需复核")
    return label


def _check_inventory(rows: list[dict], pins: dict[str, str]) -> None:
    """逐包核对审计或 SBOM 的实际条目，拒绝漏报、重复和版本漂移。

    检查所有平台的锁定包，不能用本机可见的部分安装集代替。
    """
    if len(rows) != len(pins) or {row["name"]: row["version"] for row in rows} != pins:
        raise ValueError("报告与锁定依赖清单不一致")


def _export(pins: dict[str, str], output: Path) -> None:
    """使用锁定的离线解析结果产生可归档的 CycloneDX 和审计输入。

    在全部核对成功后才写入供审计的纯文本文件，绝不包含本地项目或索引信息。
    """
    result = subprocess.run(
        ["uv", "export", "--offline", "--locked", "--format", "cyclonedx1.5"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        check=True,
    )
    sbom = json.loads(result.stdout)
    if sbom["bomFormat"] != "CycloneDX" or sbom["specVersion"] != "1.5":
        raise ValueError("SBOM 格式不符合 CycloneDX 1.5")
    _check_inventory(sbom["components"], pins)
    licenses = {name: _license(name, version) for name, version in pins.items()}
    output.mkdir(parents=True, exist_ok=True)
    (output / "sbom.cdx.json").write_bytes(result.stdout)
    (output / "licenses.json").write_text(json.dumps(licenses, indent=2), encoding="utf-8")
    (output / "public-pins.txt").write_text(
        "".join(f"{name}=={version}\n" for name, version in pins.items()), encoding="ascii"
    )


def main() -> int:
    """离线生成依赖制品，或核验 CI 提供的真实漏洞报告。

    任何缺失、跳过或已知漏洞均使核验失败。未提供审计报告时明确提示未查 CVE。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output-dir", type=Path)
    action.add_argument("--audit-report", type=Path)
    args = parser.parse_args()
    try:
        pins = _locked_packages(tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8")))
        if args.output_dir:
            _export(pins, args.output_dir)
            print(f"已核对锁、SBOM 和许可证，共 {len(pins)} 个公开包，未执行 CVE 查询")
        else:
            rows = json.loads(args.audit_report.read_text(encoding="utf-8"))["dependencies"]
            if any("skip_reason" in row or row.get("vulns") != [] for row in rows):
                raise ValueError("漏洞报告存在跳过、缺失结果或已知漏洞")
            _check_inventory(rows, pins)
            print(f"漏洞报告已核对 {len(pins)} 个锁定版本")
    except (
        KeyError,
        ValueError,
        TypeError,
        OSError,
        PackageNotFoundError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"FAIL 供应链核查 {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
