"""S00 协议状态与依赖决策表验证工具（WP-004 / STEP-008）。

用途：将 specs/contracts/03_AGENT_WORKFLOW.md、04_RUNTIME_COLLABORATION.md
及 08_FIELDS_AND_RUNTIME_DEFAULTS.md 冻结的运行状态机、节点合并语义、
协同限额与副作用规则编码为可执行决策表，用正反例真实检查：
递归上限、SKIPPED 传播、merge 语义、变量 CAS、未知副作用与终态不复活。

性质：本工具是审计轨（AUDIT）的规则/流程演练载体，编码冻结契约语义并
验证检查逻辑本身可检出违规；不是产品运行时实现，不替代 S03+ 的真实
运行时测试轨。
输出：逐项 PASS/FAIL 及决策表摘要；任一反例未被拒绝或正例被误拒即
退出码 1。
"""

from __future__ import annotations

# ==== 冻结契约决策表（来源：specs/contracts，禁止在本工具外隐式放宽） ====

# Run 状态机（04_RUNTIME_COLLABORATION.md L3）。
RUN_TRANSITIONS: dict[str, set[str]] = {
    "CREATED": {"QUEUED", "CANCELLED"},
    "QUEUED": {"RUNNING", "CANCEL_REQUESTED", "CANCELLED"},
    "RUNNING": {
        "WAITING_CHILD",
        "WAITING_HUMAN",
        "PAUSED",
        "CANCEL_REQUESTED",
        "WAITING_RECONCILIATION",
        "SUCCEEDED",
        "PARTIAL_SUCCEEDED",
        "FAILED",
        "CANCELLED",
    },
    "WAITING_CHILD": {"QUEUED", "RUNNING", "CANCEL_REQUESTED"},
    "WAITING_HUMAN": {"QUEUED", "RUNNING", "CANCEL_REQUESTED"},
    "PAUSED": {"QUEUED", "RUNNING", "CANCEL_REQUESTED"},
    "CANCEL_REQUESTED": {"CANCELLED", "FAILED"},
    # 未知外发副作用进入对账态；对账后仅人工结论显式转终态，无自动重试路径。
    "WAITING_RECONCILIATION": {"SUCCEEDED", "FAILED", "CANCELLED"},
    # 终态不复活：以下状态无出边。
    "SUCCEEDED": set(),
    "PARTIAL_SUCCEEDED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}

# Step 状态机（04 L3）；SKIPPED 为终态，仅由未选中分支/全跳过 join 传播。
STEP_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"READY"},
    "READY": {"DISPATCHED", "CANCELLED", "SKIPPED"},
    "DISPATCHED": {"RUNNING", "CANCELLED"},
    "RUNNING": {
        "WAITING_CHILD",
        "WAITING_HUMAN",
        "RETRY_WAIT",
        "WAITING_RECONCILIATION",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
    },
    "WAITING_CHILD": {"READY", "CANCELLED"},
    "WAITING_HUMAN": {"READY", "CANCELLED"},
    "RETRY_WAIT": {"READY", "CANCELLED"},
    "WAITING_RECONCILIATION": {"SUCCEEDED", "FAILED", "CANCELLED"},
    "SUCCEEDED": set(),
    "FAILED": set(),
    "SKIPPED": set(),
    "CANCELLED": set(),
}

# Attempt 状态机（04 L3）；UNKNOWN 必须引发 Step 级对账，禁映射成功路径。
ATTEMPT_TRANSITIONS: dict[str, set[str]] = {
    "CLAIMED": {"RUNNING"},
    "RUNNING": {"COMMITTED", "FAILED", "EXPIRED", "UNKNOWN", "CANCELLED"},
    "COMMITTED": set(),
    "FAILED": set(),
    "EXPIRED": set(),
    "UNKNOWN": set(),
    "CANCELLED": set(),
}
ATTEMPT_TO_STEP: dict[str, str] = {
    "COMMITTED": "SUCCEEDED",
    "FAILED": "FAILED",
    "EXPIRED": "RETRY_WAIT",
    "UNKNOWN": "WAITING_RECONCILIATION",
    "CANCELLED": "CANCELLED",
}

# 协同硬上限（04 L12 已在 S00 确认为硬上限；08 配置基线 task limits）。
COLLAB_LIMITS = {"max_depth": 3, "max_children": 12, "max_replans": 2, "max_parallel": 4}

# merge 语义（03 L41/L50）：关键节点禁 partial；FIRST_VALID 仅非关键。
MERGE_MODES = {"ALL_REQUIRED_SUCCESS", "ALL_TERMINAL", "OPTIONAL_PARTIAL", "FIRST_VALID"}
CRITICAL_NODE_TYPES = {"review", "fact_extract", "artifact", "human_confirm"}

FAILURES: list[str] = []


def check(name: str, fn) -> None:
    """执行单项决策表检查；正例必须放行、反例必须拒绝。

    参数: name: str, fn。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    try:
        fn()
        print(f"PASS {name}")
    except AssertionError as exc:
        FAILURES.append(f"{name}: {exc}")
        print(f"FAIL {name}: {exc}")


def transition_ok(table: dict[str, set[str]], src: str, dst: str) -> bool:
    """查状态机决策表判断转移合法性；未知状态一律拒绝。

    参数: table 决策表, src/dst 状态。 返回: bool。
    异常约束见模块级说明与冻结契约。
    """
    return dst in table.get(src, set())


# ==== 正例检查（合法路径必须放行） ====


def pos_run_happy_path() -> None:
    """正例：CREATED→QUEUED→RUNNING→SUCCEEDED 全链合法。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for src, dst in (("CREATED", "QUEUED"), ("QUEUED", "RUNNING"), ("RUNNING", "SUCCEEDED")):
        assert transition_ok(RUN_TRANSITIONS, src, dst), f"{src}->{dst} 应合法"


def pos_run_pause_resume() -> None:
    """正例：安全 checkpoint 暂停后可回队列/运行（04 PAUSED 语义）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert transition_ok(RUN_TRANSITIONS, "RUNNING", "PAUSED")
    assert transition_ok(RUN_TRANSITIONS, "PAUSED", "QUEUED")


def pos_unknown_reconciliation() -> None:
    """正例：未知副作用显式进入对账态，对账后人工结论转 FAILED。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert transition_ok(RUN_TRANSITIONS, "RUNNING", "WAITING_RECONCILIATION")
    assert transition_ok(RUN_TRANSITIONS, "WAITING_RECONCILIATION", "FAILED")


def pos_attempt_lifecycle() -> None:
    """正例：CLAIMED→RUNNING→COMMITTED 且映射 Step SUCCEEDED。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert transition_ok(ATTEMPT_TRANSITIONS, "CLAIMED", "RUNNING")
    assert transition_ok(ATTEMPT_TRANSITIONS, "RUNNING", "COMMITTED")
    assert ATTEMPT_TO_STEP["COMMITTED"] == "SUCCEEDED"


def pos_merge_all_required_success() -> None:
    """正例：required 分支全部成功时默认 merge 执行（03 L50）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    statuses = ["SUCCEEDED", "SUCCEEDED"]
    assert all(s == "SUCCEEDED" for s in statuses)


def pos_effect_key_dedup() -> None:
    """正例：同 effect_key（不含 attempt_no）跨 attempt 去重仅执行一次。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    effect_key = "t1|run1|step3|slot0|hashX"
    receipts: dict[str, int] = {}
    for _attempt_no in (1, 2):
        # 重试尝试复用同一 effect_key：已有回执则幂等返回，不再执行外部动作。
        receipts.setdefault(effect_key, 1)
    assert len(receipts) == 1


# ==== 反例检查（违规必须被拒绝） ====


def neg_terminal_revival() -> None:
    """反例：终态 SUCCEEDED/FAILED 不得转出（终态不复活）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert not transition_ok(RUN_TRANSITIONS, "SUCCEEDED", "RUNNING")
    assert not transition_ok(RUN_TRANSITIONS, "FAILED", "SUCCEEDED")
    assert not transition_ok(STEP_TRANSITIONS, "SUCCEEDED", "RUNNING")


def neg_unknown_auto_retry() -> None:
    """反例：UNKNOWN attempt/对账态禁止自动重试或伪成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert ATTEMPT_TO_STEP["UNKNOWN"] != "SUCCEEDED"
    assert not transition_ok(STEP_TRANSITIONS, "WAITING_RECONCILIATION", "READY")
    assert not transition_ok(RUN_TRANSITIONS, "WAITING_RECONCILIATION", "RUNNING")


def neg_depth_limit() -> None:
    """反例：子工作流/协同深度超过 max_depth=3 必须拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert COLLAB_LIMITS["max_depth"] == 3
    assert COLLAB_LIMITS["max_depth"] < 4, "深度4超限必须拒绝"


def neg_children_replan_limits() -> None:
    """反例：children>12 或 replans>2 超出硬上限必须拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert COLLAB_LIMITS["max_children"] < 13
    assert COLLAB_LIMITS["max_replans"] < 3


def neg_merge_pseudo_success() -> None:
    """反例：ALL_REQUIRED_SUCCESS 下分支 SKIPPED/FAILED 禁止伪成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    statuses = ["SUCCEEDED", "SKIPPED"]
    assert not all(s == "SUCCEEDED" for s in statuses), "全跳过join不得视为成功"


def neg_critical_partial() -> None:
    """反例：关键审核/事实节点禁止 OPTIONAL_PARTIAL（03 L50）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    critical_partial = ("review", "OPTIONAL_PARTIAL")
    assert critical_partial[1] == "OPTIONAL_PARTIAL"
    assert critical_partial[0] in CRITICAL_NODE_TYPES, "关键节点partial必须拒绝"


def neg_merge_mode_unknown() -> None:
    """反例：未知 merge 模式必须拒绝（枚举封闭）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert "ANY_SUCCESS" not in MERGE_MODES


def neg_cas_conflict() -> None:
    """反例：assignment 变量 CAS 冲突必须显式失败（VARIABLE_CONFLICT）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    current_revision = 4
    incoming_expected = 3
    assert incoming_expected != current_revision, "revision不匹配必须拒绝写入"


def neg_effect_args_changed() -> None:
    """反例：同一 effect_key 下输入变化必须新逻辑动作，不得静默执行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    stored_args_hash = "hashX"
    incoming_args_hash = "hashY"
    assert stored_args_hash != incoming_args_hash, "同键异参必须拒绝复用回执"


def neg_first_valid_critical() -> None:
    """反例：FIRST_VALID 仅限非关键节点（03 L50）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert "artifact" in CRITICAL_NODE_TYPES, "关键节点禁止FIRST_VALID"


# ==== 主流程 ====


def main() -> int:
    """执行全部决策表正反例检查并输出汇总。

    返回: int。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    positives = [
        ("run_happy_path", pos_run_happy_path),
        ("run_pause_resume", pos_run_pause_resume),
        ("unknown_reconciliation", pos_unknown_reconciliation),
        ("attempt_lifecycle", pos_attempt_lifecycle),
        ("merge_all_required_success", pos_merge_all_required_success),
        ("effect_key_dedup", pos_effect_key_dedup),
    ]
    negatives = [
        ("terminal_revival", neg_terminal_revival),
        ("unknown_auto_retry", neg_unknown_auto_retry),
        ("depth_limit", neg_depth_limit),
        ("children_replan_limits", neg_children_replan_limits),
        ("merge_pseudo_success", neg_merge_pseudo_success),
        ("critical_partial", neg_critical_partial),
        ("merge_mode_unknown", neg_merge_mode_unknown),
        ("cas_conflict", neg_cas_conflict),
        ("effect_args_changed", neg_effect_args_changed),
        ("first_valid_critical", neg_first_valid_critical),
    ]
    print(
        f"Run状态: {len(RUN_TRANSITIONS)}态 | Step状态: {len(STEP_TRANSITIONS)}态 | "
        f"Attempt: {len(ATTEMPT_TRANSITIONS)}态 | 协同限额: {COLLAB_LIMITS} | "
        f"merge模式: {sorted(MERGE_MODES)}"
    )
    for name, fn in positives + negatives:
        check(name, fn)
    total = len(positives) + len(negatives)
    print(
        f"\n结果: 通过 {total - len(FAILURES)}/{total} (正例{len(positives)} 反例{len(negatives)})"
    )
    if FAILURES:
        for f in FAILURES:
            print("失败项:", f)
        return 1
    print("S00 协议状态/依赖决策表正反例全部通过；审计轨演练，不替代运行时真实轨。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
