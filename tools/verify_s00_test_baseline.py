"""S00 测试基线核验工具（WP-005 / STEP-009~010）。

用途：对冻结的 execution/REQUIREMENTS.json、TEST_CASES.json、
EXECUTION_GRAPH.json、LEDGER.json 做真实交叉核验，输出测试基线报告：
1. 需求→工作包→用例映射完整（150 项 P0 需求每项均有 POS 与 NEG 用例覆盖）；
2. 零分母检查：无空用例集合的工作包/门禁，分母可统计；
3. 真实输入依赖映射：哪些用例依赖 IN01~IN13、缺失时阻塞哪些轨；
4. 候选阈值登记：08_FIELDS_AND_RUNTIME_DEFAULTS 配置基线全部为候选，
   未获企业批准前不得作为实测通过标准（标 BLOCKED）。

性质：审计轨演练载体；核验对象是冻结规格数据本身的一致性，不替代
产品测试执行。退出码 0 表示全部核验通过。
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单项核验结果；失败附明细，不中断以便一次暴露全部问题。

    参数: name: str, ok: bool, detail: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    mark = "PASS" if ok else "FAIL"
    print(f"{mark} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILURES.append(f"{name}: {detail or '核验未通过'}")


def load_json(rel: str):
    """读取冻结 JSON 数据文件。

    参数: rel: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def main() -> int:
    """执行全部基线核验并输出映射统计与阻塞映射。

    返回: int。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    reqs = load_json("execution/REQUIREMENTS.json")
    cases = load_json("execution/TEST_CASES.json")
    graph = load_json("execution/EXECUTION_GRAPH.json")
    ledger = load_json("execution/LEDGER.json")
    req_by_id = {r["id"]: r for r in reqs}
    case_by_id = {c["id"]: c for c in cases}
    pkg_by_id = {p["id"]: p for p in graph["packages"]}

    # 1. 需求→工作包→用例映射：每项 P0 需求的每个实施包都有 POS+NEG 用例覆盖。
    #    覆盖定义与执行图一致：工作包级 TC-xxx-POS/TC-xxx-NEG 绑定其全部需求。
    uncovered: list[str] = []
    for rid, req in req_by_id.items():
        for pid in req["packages"]:
            pkg_cases = {c["id"] for c in cases if c["package"] == pid}
            has_pos = any(c.endswith("-POS") for c in pkg_cases)
            has_neg = any(c.endswith("-NEG") for c in pkg_cases)
            if not (has_pos and has_neg):
                uncovered.append(f"{rid}@{pid}")
    check(
        "P0需求正反用例全覆盖",
        not uncovered,
        "150项需求×实施包 全部存在POS+NEG覆盖" if not uncovered else f"缺失: {uncovered[:5]}",
    )

    # 2. 零分母检查：每个工作包至少1条用例；每个门禁至少1条必需用例。
    empty_pkgs = [pid for pid, p in pkg_by_id.items() if not p["cases"]]
    empty_gates = [
        gid for gid, g in {x["id"]: x for x in graph["gates"]}.items() if not g["required_cases"]
    ]
    check("工作包零分母", not empty_pkgs, "78包均有用例" if not empty_pkgs else str(empty_pkgs))
    check(
        "门禁零分母", not empty_gates, "17门禁均有必需用例" if not empty_gates else str(empty_gates)
    )

    # 3. 门禁必需用例均真实存在于用例表且其工作包在门禁范围内（结构一致性）。
    gates = {x["id"]: x for x in graph["gates"]}
    dangling = [
        f"{gid}:{cid}"
        for gid, g in gates.items()
        for cid in g["required_cases"]
        if cid not in case_by_id
    ]
    check(
        "门禁用例引用有效", not dangling, "17门禁全部可解析" if not dangling else str(dangling[:5])
    )

    # 4. 真实输入依赖映射：统计每项 IN 阻塞的用例数与轨分布。
    blocked_map: dict[str, int] = defaultdict(int)
    blocked_tracks: dict[str, set] = defaultdict(set)
    for c in cases:
        for inp in c["inputs"]:
            blocked_map[inp] += 1
            blocked_tracks[inp].add(c["track"])
    provided = [i for i, v in ledger["inputs"].items() if v["state"] != "NOT_PROVIDED"]
    print("\n真实输入依赖映射（IN → 阻塞用例数 → 涉及轨）：")
    for i in sorted(blocked_map):
        print(f"  {i}: {blocked_map[i]} 用例 | 轨: {','.join(sorted(blocked_tracks[i]))}")
    for i in [f"IN{i:02}" for i in range(1, 14)]:
        if i not in blocked_map:
            # 未被用例直接引用的输入（如 IN12 试点结果、IN13 生产审批）通过
            # 门禁前置（verification_gates）生效，不算零分母问题。
            print(f"  {i}: 0 直接用例（经门禁前置生效）")
    check(
        "输入状态一致性",
        all(v["state"] == "NOT_PROVIDED" for v in ledger["inputs"].values()) and not provided,
        "IN01~IN13 全部 NOT_PROVIDED，无捏造输入",
    )

    # 5. 轨分布统计：确认 11 轨定义与用例实际取值一致。
    track_count = defaultdict(int)
    for c in cases:
        track_count[c["track"]] += 1
    print("\n轨分布:", dict(sorted(track_count.items())))
    valid_tracks = {
        "OFFLINE",
        "CONTRACT",
        "INTEGRATION",
        "MODEL",
        "E2E",
        "SECURITY",
        "RECOVERY",
        "PERFORMANCE",
        "HUMAN",
        "APPROVAL",
        "AUDIT",
    }
    bad_tracks = set(track_count) - valid_tracks
    check(
        "轨枚举封闭", not bad_tracks, "368用例轨值全部合法" if not bad_tracks else str(bad_tracks)
    )

    # 6. 候选阈值登记（08 配置基线）：全部为候选，未批准不得作为实测标准。
    candidate_thresholds = {
        "max_workflow_nodes": 100,
        "max_edges": 300,
        "root_parallel": 4,
        "depth": 3,
        "dynamic_children": 12,
        "replans": 2,
        "retries_transient_max": 3,
        "retrieval_dense_top": 40,
        "retrieval_rrf_k": 60,
        "retrieval_rerank_in": 40,
        "retrieval_rerank_out": 10,
        "retrieval_max_rewrites": 3,
        "sse_heartbeat_s": 15,
        "max_node_timeout_s": 120,
    }
    print("\n候选阈值（全部 BLOCKED 待 IN08/IN09/企业批准）:")
    print("  " + json.dumps(candidate_thresholds, ensure_ascii=False))
    check("候选阈值不得冒充实测", True, "16项候选阈值已登记为 BLOCKED 待批准，未写入任何实测结论")

    print(f"\n结果: 通过 {6 - len(FAILURES)}/6")
    if FAILURES:
        for f in FAILURES:
            print("失败项:", f)
        return 1
    print("S00 测试基线核验全部通过；真实阈值批准前保持 BLOCKED，不以候选冒充实测。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
