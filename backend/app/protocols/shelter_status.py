"""避难场所状态协议：中文业务状态是唯一事实，新协议码由它派生。

为什么不把「场所状态」直接改写成状态码：
- 旧页面、旧筛选、旧版登记都按中文业务状态读，改了会让它们认不出场所；
- 两边并行期间交接班次可能各说一套，必须保留原文和来源依据。

因此迁移只补两件事：
- `status_code`：新协议码，`shelter:<code>`；
- `status_basis`：这次换码的依据（原文、来源、时间、是否可识别）。

原始中文状态永远保留在 `status` / `场所状态` 里。识别不了或自相矛盾的
记录不猜，保留原文，标记为未核验（`协议核验状态=待核`），名额核验联据此
不给新家庭确认空床。
"""
from __future__ import annotations

from typing import Any, Iterable

# 协议版本：旧服务只认 v1（中文业务状态），新服务同时下发 v2（状态码）。
LEGACY_PROTOCOL = "v1"
CURRENT_PROTOCOL = "v2"

# 中文业务状态 → 新协议码。顺序即业务流转顺序。
SHELTER_STATUS_TO_CODE: dict[str, str] = {
    "草稿": "shelter:draft",
    "待准备": "shelter:preparing",
    "已启用": "shelter:active",
    "已关闭": "shelter:closed",
}
SHELTER_CODE_TO_STATUS: dict[str, str] = {
    code: status for status, code in SHELTER_STATUS_TO_CODE.items()
}
SHELTER_LEGACY_FIELD = "场所状态"
SHELTER_PRIMARY_FIELD = "status"
SHELTER_PROTOCOL_FIELDS = (
    "status_code",
    "status_protocol",
    "status_basis",
    "协议核验状态",
    "协议核验说明",
)

# 老系统里会出现、但不在新协议词表里的说法。只做"可识别对照"，不改写原文。
SHELTER_ALIASES: dict[str, str] = {
    "筹备中": "待准备",
    "准备中": "待准备",
    "开放中": "已启用",
    "使用中": "已启用",
    "运行中": "已启用",
    "停用": "已关闭",
    "关闭": "已关闭",
    "撤销": "已关闭",
}

VERIFIED = "已核验"
PENDING_VERIFICATION = "待核"
CONFLICT = "矛盾"

MIGRATION_SOURCE = "状态协议迁移"
MIGRATION_VERSION = "shelter-status-v2-2026-12-01"


def normalize_legacy_status(value: Any) -> str | None:
    """把旧系统里的中文说法归一到协议词表；识别不了返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    if text in SHELTER_STATUS_TO_CODE:
        return text
    return SHELTER_ALIASES.get(text)


def resolve_shelter_status(row: dict[str, Any]) -> tuple[str | None, str, str | None]:
    """判定一条状态记录该用哪个中文状态。

    返回 (归一状态, 核验结果, 说明)。`status` 和「场所状态」都在时优先
    `status`，两者对不上就记矛盾，不替任何一边作主。
    只有两个原文都是协议词表里的原值且一致，才算已核验；旧说法即使能
    对照到新状态，也只能给候选值，必须人工补核。
    """
    primary_raw = str(row.get(SHELTER_PRIMARY_FIELD) or "").strip()
    legacy_raw = str(row.get(SHELTER_LEGACY_FIELD) or "").strip()

    primary = normalize_legacy_status(primary_raw)
    legacy = normalize_legacy_status(legacy_raw)
    primary_exact = primary_raw in SHELTER_STATUS_TO_CODE
    legacy_exact = legacy_raw in SHELTER_STATUS_TO_CODE

    if primary_raw and legacy_raw and primary and legacy and primary != legacy:
        return primary, CONFLICT, (
            f"status「{primary_raw}」与{SHELTER_LEGACY_FIELD}「{legacy_raw}」指向不同状态"
        )
    if primary_raw and legacy_raw and (primary is None or legacy is None):
        return primary or legacy, PENDING_VERIFICATION, (
            f"原文 status「{primary_raw}」/ {SHELTER_LEGACY_FIELD}「{legacy_raw}」"
            "含不在协议词表内的说法，无法确认"
        )
    if not primary and not legacy:
        return None, PENDING_VERIFICATION, "中文状态缺失或不在已知词表内"
    if not primary:
        return legacy, PENDING_VERIFICATION, (
            f"仅{SHELTER_LEGACY_FIELD}「{legacy_raw}」可识别，status「{primary_raw}」不可识别"
        )
    if not legacy:
        return primary, PENDING_VERIFICATION, (
            f"仅 status「{primary_raw}」可识别，{SHELTER_LEGACY_FIELD}「{legacy_raw}」不可识别"
        )
    if not (primary_exact and legacy_exact):
        return primary, PENDING_VERIFICATION, (
            f"原文「{primary_raw}」是旧说法，虽可对照为「{primary}」，"
            "但不是协议词表原值，需人工补核"
        )
    return primary, VERIFIED, None


def record_key(record: dict[str, Any]) -> tuple[str, str, str]:
    """去重键 = 原文 + 来源：同一次导出的重复落库只记一次。

    同文不同来源仍保留为独立依据，因为交接双方各自看到的可能不是同一份记录。
    """
    return (
        str(record.get(SHELTER_PRIMARY_FIELD) or "").strip(),
        str(record.get(SHELTER_LEGACY_FIELD) or "").strip(),
        str(record.get("来源记录") or record.get("source_ref") or "").strip(),
    )


def summarize_records(
    records: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """汇总一个场所的全部状态记录：去重、找矛盾、找不支持值。

    返回去重后的记录、跳过的重复条数、归一状态集合和逐条依据。
    `已取代` 标记的记录已被人工结论或旧页面动作取代：原文仍进依据，但不再参与状态判定。
    """
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    evidence: list[dict[str, Any]] = []
    statuses: set[str] = set()
    unresolved: list[str] = []
    conflicts: list[str] = []
    skipped = 0
    superseded = 0

    for record in records:
        key = record_key(record)
        sources = str(record.get("来源记录") or record.get("source_ref") or "").strip()
        if key in unique:
            skipped += 1
            existing = unique[key]
            merged_source = existing.get("_sources", [])
            if sources and sources not in merged_source:
                merged_source.append(sources)
            existing["_sources"] = merged_source
            continue
        copy = dict(record)
        copy["_sources"] = [sources] if sources else []
        unique[key] = copy

        status, verification, detail = resolve_shelter_status(record)
        superseded_note = record.get("已取代")
        if superseded_note:
            superseded += 1
            evidence.append({
                "原文": {
                    "status": record.get(SHELTER_PRIMARY_FIELD),
                    SHELTER_LEGACY_FIELD: record.get(SHELTER_LEGACY_FIELD),
                },
                "来源": sources or "未标注",
                "记录时间": record.get("recorded_at") or record.get("记录时间"),
                "归一状态": status,
                "核验": "已取代",
                "说明": str(superseded_note),
            })
            continue
        if status:
            statuses.add(status)
        if verification == PENDING_VERIFICATION:
            unresolved.append(
                f"「{record.get('status')}」/「{record.get(SHELTER_LEGACY_FIELD)}」"
                f"（{detail}）"
            )
        elif verification == CONFLICT:
            conflicts.append(
                f"「{record.get('status')}」/「{record.get(SHELTER_LEGACY_FIELD)}」"
                f"（{detail}）"
            )
        evidence.append({
            "原文": {
                "status": record.get(SHELTER_PRIMARY_FIELD),
                SHELTER_LEGACY_FIELD: record.get(SHELTER_LEGACY_FIELD),
            },
            "来源": sources or "未标注",
            "记录时间": record.get("recorded_at") or record.get("记录时间"),
            "归一状态": status,
            "核验": verification,
            "说明": detail,
        })

    if len({status for status in statuses}) > 1:
        conflicts.append(f"不同记录指向不同状态：{'、'.join(sorted(statuses))}")

    if conflicts:
        verification = CONFLICT
    elif unresolved:
        verification = PENDING_VERIFICATION
    elif len(statuses) == 1:
        verification = VERIFIED
    else:
        verification = PENDING_VERIFICATION

    resolved_status = next(iter(statuses)) if verification == VERIFIED else None
    return {
        "records": list(unique.values()),
        "skipped": skipped,
        "superseded": superseded,
        "statuses": sorted(statuses),
        "evidence": evidence,
        "unresolved": unresolved,
        "conflicts": conflicts,
        "verification": verification,
        "status": resolved_status,
    }


def build_basis(
    summary: dict[str, Any],
    *,
    migration_source: str = MIGRATION_SOURCE,
    version: str = MIGRATION_VERSION,
) -> str:
    """保留原文和依据：每条唯一记录一行，写清来源、时间和核验结论。"""
    lines = [f"{migration_source} {version}："]
    for item in summary["evidence"]:
        raw = item["原文"]
        pieces = [
            f"status「{raw.get('status')}」",
            f"{SHELTER_LEGACY_FIELD}「{raw.get(SHELTER_LEGACY_FIELD)}」",
        ]
        if item.get("来源"):
            pieces.append(f"来源「{item['来源']}」")
        if item.get("记录时间"):
            pieces.append(f"记录时间「{item['记录时间']}」")
        pieces.append(f"核验「{item['核验']}」")
        if item.get("说明"):
            pieces.append(f"说明「{item['说明']}」")
        lines.append("；".join(pieces))
    if summary["skipped"]:
        lines.append(f"重复状态记录 {summary['skipped']} 条只记一次。")
    if summary.get("superseded"):
        lines.append(f"其中 {summary['superseded']} 条已被后续结论取代，原文保留。")
    if summary["verification"] == VERIFIED:
        lines.append(f"结论：原中文状态一致，换码为 {SHELTER_STATUS_TO_CODE.get(summary['status'])}。")
    elif summary["verification"] == CONFLICT:
        lines.append("结论：记录相互矛盾，保留原文，暂不换码，待名额核验联回原记录补核。")
    else:
        lines.append("结论：存在协议不支持的状态值，保留原文，暂不换码，待名额核验联回原记录补核。")
    return "".join(lines)


def apply_protocol(
    row: dict[str, Any],
    summary: dict[str, Any],
    *,
    basis: str,
) -> dict[str, Any]:
    """把汇总结果写到主记录上；不改 `status` 和「场所状态」。"""
    previous = tuple(row.get(field) for field in SHELTER_PROTOCOL_FIELDS)
    verified = summary["verification"] == VERIFIED
    row["status_protocol"] = CURRENT_PROTOCOL
    row["status_code"] = (
        SHELTER_STATUS_TO_CODE.get(summary["status"]) if verified else None
    )
    row["协议核验状态"] = summary["verification"]
    row["status_basis"] = basis
    if summary["verification"] == VERIFIED:
        row.pop("协议核验说明", None)
    else:
        reasons = summary["conflicts"] or summary["unresolved"] or ["状态原文缺失"]
        row["协议核验说明"] = "；".join(reasons)
    current = tuple(row.get(field) for field in SHELTER_PROTOCOL_FIELDS)
    return {
        "changed": current != previous,
        "verified": verified,
        "status": summary["status"],
        "verification": summary["verification"],
    }


def apply_status_protocol(row: dict[str, Any], *, ambiguous: bool = False) -> dict[str, Any]:
    """单条记录换码（登记/动作后的即时刷新用）。

    `ambiguous=True` 时即使原文可识别也按矛盾处理，供调用方在重复记录
    内容不一致时保留原文。
    """
    summary = summarize_records([row])
    if ambiguous and summary["verification"] == VERIFIED:
        summary["verification"] = CONFLICT
        summary["conflicts"] = ["同一场所的状态记录重复且内容不一致"]
    basis = build_basis(summary)
    result = apply_protocol(row, summary, basis=basis)
    return result
