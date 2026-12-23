"""只读校验 V3.0 启动规格、执行图、追踪关系及状态。

本工具仅验证静态一致性，不开发业务功能、不执行产品测试或真实审批。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name: str):
    """从启动包读取结构化规范，保持中文及原始ID。"""
    return json.loads((ROOT / "execution" / name).read_text(encoding="utf-8"))


def validate(graph, reqs, cases, ledger, initial=False):
    """校验唯一ID、依赖DAG、逐级引用、覆盖和初始状态。

    测试和批准真实性须由项目质量门禁及人工实际证据验证。
    本函数只拒绝结构性错误及明显无证据的PASS。
    """
    errors = []
    def check(ok, message):
        if not ok:
            errors.append(message)
    def keyed(items, kind):
        ids = [x["id"] for x in items]
        check(len(ids) == len(set(ids)), f"{kind} ID重复")
        return {x["id"]: x for x in items}

    pp = keyed(graph["packages"], "WP")
    ss = keyed(graph["steps"], "STEP")
    gg = keyed(graph["gates"], "Gate")
    rr = keyed(reqs, "Requirement")
    cc = keyed(cases, "Case")
    ph = keyed(graph["phases"], "Phase")
    check(len(ph) == 13 and len(pp) == 78 and len(ss) == 156, "阶段/工作包/步骤数量错误")
    check(set(ph) == {f"S{i:02}" for i in range(13)}, "阶段ID不完整")
    check(all(v == 6 for v in Counter(p["phase"] for p in pp.values()).values()), "各阶段工作包数量错误")
    check(set(p["phase"] for p in pp.values()) == set(ph), "阶段未绑定工作包")
    check(len(rr) == 150 and len(cc) == 368 and len(gg) == 17, "冻结需求/Case/门禁数量不一致")
    check(set(s["order"] for s in ss.values()) == set(range(1, len(ss)+1)), "执行序号不连续")
    check(set(c["id"] for c in cases if c["id"].startswith("N")) == {f"N{i:02}-EXEC" for i in range(1,21)}, "P0节点用例不完整")
    for m in range(1,28):
        check(f"M{m:02}-R01" in rr and f"M{m:02}-R02" in rr, f"模块{m}需求缺失")
        check(len(list((ROOT / "specs/modules").glob(f"M{m:02}_*.md"))) == 1, f"模块{m}文档缺失")
    inp = set(ledger["inputs"])
    check(inp == {f"IN{i:02}" for i in range(1,14)}, "输入登记不完整")
    all_nodes = set(ss) | set(gg)
    edges = {k: set() for k in all_nodes}
    for p in pp.values():
        check(len(p["steps"]) == 2 and all(s in ss for s in p["steps"]), f"{p['id']}步骤无效")
        if not all(s in ss for s in p["steps"]): continue
        a,b=p["steps"]
        check(ss[a]["package"] == p["id"] and ss[b]["package"] == p["id"], f"{p['id']}步骤反向引用错误")
        check(ss[a]["order"]+1==ss[b]["order"] and ss[b]["kind"]=="VERIFY", f"{p['id']}步骤顺序错误")
        check(len(p["modules"])>0 and all(m in {f"M{i:02}" for i in range(1,28)} for m in p["modules"]), f"{p['id']}模块非法")
        check(set(p["requirements"]) == {r["id"] for r in rr.values() if p["id"] in r["packages"]}, f"{p['id']}需求反向引用错误")
        check(set(p["cases"]) == {c["id"] for c in cc.values() if c["package"] == p["id"]}, f"{p['id']}Case反向引用错误")
        for d in p["engineering_dependencies"]:
            check(d in pp, f"{p['id']} E依赖不存在")
        if all(d in pp for d in p["engineering_dependencies"]):
            check(set(ss[a]["engineering_predecessors"]) == {pp[d]["steps"][1] for d in p["engineering_dependencies"]}, f"{p['id']} E依赖不同步")
        check(set(ss[b]["engineering_predecessors"]) == {a}, f"{p['id']}实施验证前置不一致")
        check(set(ss[b]["cases"]) == set(p["cases"]), f"{p['id']}验证Case不同步")
        check(set(p["verification_gates"]) <= set(gg) | inp, f"{p['id']} V引用不存在")
    for s in ss.values():
        for d in s["engineering_predecessors"]:
            check(d in ss and ss[d]["order"] < s["order"], f"{s['id']} E依赖非法/乱序 {d}")
            if d in ss: edges[s["id"]].add(d)
        for d in s["verification_gates"]:
            check(d in gg or d in inp, f"{s['id']} V依赖非法 {d}")
            if d in gg: edges[s["id"]].add(d)
        check(s["package"] in pp and s["phase"] in ph, f"{s['id']}所属包或阶段不存在")
    for r in rr.values():
        check((ROOT / r["source"]).is_file(), f"{r['id']}源文档不存在")
        check(bool(r["packages"]) and set(r["packages"]) <= set(pp), f"{r['id']}无实施包或非法包")
        check(any(r["id"] in c["requirements"] for c in cc.values()), f"{r['id']}无验收用例")
    for c in cc.values():
        i=c["id"]
        check(c["package"] in pp and c["step"] in ss, f"{i}工作包/步骤非法")
        check(bool(c["scenario"]) and bool(c["expected"]), f"{i}缺场景或验收标准")
        check(c["track"] in {"OFFLINE","CONTRACT","INTEGRATION","MODEL","E2E","SECURITY","RECOVERY","PERFORMANCE","HUMAN","APPROVAL","AUDIT"}, f"{i}轨非法")
        check(set(c["inputs"]) <= inp, f"{i}输入不存在")
        check(bool(c["requirements"]) and set(c["requirements"]) <= set(rr), f"{i}需求引用不存在")
        check(all(c["package"] in rr[r]["packages"] for r in c["requirements"] if r in rr), f"{i}需求工作包不一致")
        check(not (c["engineering_required"] and c["inputs"]), f"{i}真实外部前提错误混入E")
        check(not (c["engineering_required"] and c["track"] in {"MODEL","HUMAN","APPROVAL","PERFORMANCE"}), f"{i}真实轨错误混入E")
    for g in gg.values():
        for d in g["predecessor_gates"]:
            check(d in gg,f"{g['id']}前置门禁不存在")
            if d in gg: edges[g["id"]].add(d)
        check(set(g["packages"]) <= set(pp), f"{g['id']}门禁包不存在")
        check(bool(g["required_cases"]) and set(g["required_cases"]) <= set(cc), f"{g['id']}门禁用例不存在")
        for cid in g["required_cases"]:
            if cid in cc:
                check(cc[cid]["package"] in g["packages"], f"{g['id']}不属于门禁包的Case")
                edges[g["id"]].add(cc[cid]["step"])
    # 同时检查E、V和Gate完成条件，防止验收门禁互为前置。
    pending = {k: set(v) for k,v in edges.items()}
    while pending:
        ready={k for k,v in pending.items() if not v}
        if not ready:
            errors.append("E/V/Gate存在循环依赖: "+",".join(sorted(pending)[:10]))
            break
        pending={k:v-ready for k,v in pending.items() if k not in ready}
    check(set(gg["G-TECH"]["packages"]) == {f"WP-{i:03}" for i in range(1,76)}, "技术准入范围错误")
    check(set(gg["G-TECH"]["required_cases"]) == {c["id"] for c in cc.values() if int(c["package"][3:])<=75}, "技术准入用例遗漏")
    check(gg["G-PILOT-AUTH"]["predecessor_gates"]==["G-TECH"], "试点审批顺序错误")
    check(gg["G-PILOT-RESULT"]["predecessor_gates"]==["G-PILOT-AUTH"], "试点结果顺序错误")
    check(gg["G-PROD-AUTH"]["predecessor_gates"]==["G-PILOT-RESULT"], "生产审批顺序错误")
    check("IN12" not in ss["STEP-153"]["verification_gates"], "试点结果不能成为执行试点前置")
    for k, expected, start in (("steps",ss,"NOT_STARTED"),("cases",cc,"NOT_RUN"),("gates",gg,"NOT_RUN")):
        records = ledger[k]
        check(set(records)==set(expected), f"{k}台账ID不一致")
        for rid,record in records.items():
            state=record["state"]
            if initial: check(state==start, f"首次状态非法 {rid}={state}")
            allowed={"NOT_STARTED","IN_PROGRESS","IMPLEMENTED","ENGINEERING_PASS","VERIFIED","BLOCKED","FAIL"} if k=="steps" else {"NOT_RUN","PASS","FAIL","BLOCKED","NA"}
            check(state in allowed, f"{rid}状态非法")
            if state in {"PASS","ENGINEERING_PASS","VERIFIED"}:
                check(bool(record.get("evidence")),f"{rid}无证据却通过")
            if state=="NA":
                check(False, f"{rid}冻结P0验收不允许NA，须正式变更基线")
    if initial:
        check(all(x["state"]=="NOT_PROVIDED" for x in ledger["inputs"].values()),"初始输入不应已提供")
        check(ledger["deploy"]["state"]=="NOT_AUTHORIZED","初始部署状态非法")
    for cid,c in cc.items():
        if ledger["cases"].get(cid,{}).get("state")=="PASS":
            check(all(ledger["inputs"].get(x,{}).get("state")=="APPROVED" for x in c["inputs"]), f"{cid}真实前提未批准")
    for sid,step in ss.items():
        st=ledger["steps"].get(sid,{}).get("state")
        if st in {"ENGINEERING_PASS","VERIFIED"}:
            check(all(ledger["steps"].get(d,{}).get("state") in {"ENGINEERING_PASS","VERIFIED"} for d in step["engineering_predecessors"]), f"{sid}工程前置未通过")
            if st=="VERIFIED" or step["kind"]!="VERIFY":
                check(all(ledger["gates"].get(d,{}).get("state")=="PASS" if d in gg else ledger["inputs"].get(d,{}).get("state")=="APPROVED" for d in step["verification_gates"]), f"{sid}实际门禁前置未满足")
            if step["kind"]=="VERIFY":
                selected=[c for c in step["cases"] if st=="VERIFIED" or cc[c]["engineering_required"]]
                check(all(ledger["cases"].get(c,{}).get("state")=="PASS" for c in selected),f"{sid}用例未通过")
    for gid,g in gg.items():
        if ledger["gates"].get(gid,{}).get("state")=="PASS":
            check(all(ledger["cases"].get(c,{}).get("state")=="PASS" for c in g["required_cases"]), f"{gid}用例未通过")
            check(all(ledger["gates"].get(d,{}).get("state")=="PASS" for d in g["predecessor_gates"]), f"{gid}前置门禁未通过")
            if g["kind"]!="ENGINEERING":
                check(bool(ledger["gates"][gid].get("approval_ref")),f"{gid}缺实际批准凭证引用")
    return errors


def verify_manifest(initial):
    """核对冻结文件哈希；已有研发目录允许状态及交接文档合法更新。"""
    errors=[]
    manifest=(ROOT/"PACKAGE_MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    mutable={"execution/LEDGER.json","execution/HANDOFF.md","execution/DEFECTS.md","execution/DECISIONS.md"}
    for line in manifest:
        digest,rel=line.split("  ",1)
        if not initial and rel in mutable: continue
        path=ROOT/rel
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            errors.append("文件缺失或hash不符: "+rel)
    if initial:
        expected={line.split("  ",1)[1] for line in manifest}
        # 统一使用 POSIX 风格分隔符比对：Windows 下 Path 字符串为反斜杠，
        # 而冻结清单固定为正斜杠，直接 str() 比对会在 Windows 上全部误判。
        # 同时排除顶层开发/缓存目录（.git/.venv/.idea 等）：初始清单校验的
        # 设计对象是全新解压的规格包，真实开发机上的版本库、虚拟环境和
        # IDE 缓存不属于包内容，纳入比对会掩盖真实差异。
        # 统一使用 POSIX 风格分隔符比对：Windows 下 Path 字符串为反斜杠，
        # 而冻结清单固定为正斜杠，直接 str() 比对会在 Windows 上全部误判。
        # 开发目录判断必须基于"相对路径"首段：ROOT 为绝对路径时 p.parts[0]
        # 是盘符而非相对首段，误用会导致 .git/.venv 等目录无法被排除。
        # 排除对象：顶层开发/缓存目录（.git/.venv/.idea 等）与 uv.lock——
        # 初始清单校验的设计对象是全新解压的规格包，版本库、虚拟环境、
        # IDE 缓存和项目自身依赖锁均属工作区管理内容，不属于包内容。
        actual=set()
        for p in ROOT.rglob("*"):
            if not p.is_file(): continue
            rel=p.relative_to(ROOT)
            if (p.name=="PACKAGE_MANIFEST.sha256" or "__pycache__" in p.parts
                    or rel.parts[0].startswith(".") or rel.name=="uv.lock"):
                continue
            actual.add(rel.as_posix())
        if expected!=actual: errors.append("初始包文件清单不一致")
    return errors


def main():
    """读取参数，运行静态核验和可重复的负例自测。"""
    parser=argparse.ArgumentParser()
    parser.add_argument("--initial",action="store_true")
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    graph,reqs,cases,ledger=(load(n) for n in ("EXECUTION_GRAPH.json","REQUIREMENTS.json","TEST_CASES.json","LEDGER.json"))
    errors=validate(graph,reqs,cases,ledger,args.initial)+verify_manifest(args.initial)
    if args.self_test:
        # 每个负例独立变异，确保遗漏、循环、假通过、无授权等确实被识别。
        g=copy.deepcopy(graph);g["steps"][0]["engineering_predecessors"]=["STEP-002"]
        a=copy.deepcopy(cases);a[0]["requirements"]=["NON_EXISTENT"]
        # 负例3模拟"无证据假PASS"：状态与证据必须同时清空。研发推进后
        # 真实台账的合法记录会自带证据，若仅改状态，变异将退化为合法记录
        # 而失去检测意义（已实测复现该退化），故显式清空 evidence 字段。
        l=copy.deepcopy(ledger)
        l["cases"][cases[0]["id"]]["state"]="PASS"
        l["cases"][cases[0]["id"]]["evidence"]=[]
        l["cases"][cases[0]["id"]]["commit"]=None
        z=copy.deepcopy(graph);z["gates"][-1]["predecessor_gates"]=["G-PROD-AUTH"]
        tests=[(g,reqs,cases,ledger),(graph,reqs,a,ledger),(graph,reqs,cases,l),(z,reqs,cases,ledger)]
        for i,entry in enumerate(tests,1):
            if not validate(*entry):
                errors.append(f"负例自测 {i} 未检测出错误")
        print(f"Negative fixture checks: {len(tests)}")
    if errors:
        for error in errors: print("FAIL:",error)
        return 1
    print(f"Static package PASS | modules=27 | phases={len(graph['phases'])} | work_packages={len(graph['packages'])} | steps={len(graph['steps'])} | requirements={len(reqs)} | cases={len(cases)} | gates={len(graph['gates'])}")
    print("仅规格静态校验通过；未执行产品代码、真实模型、真实业务和生产验收。")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
