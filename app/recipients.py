from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import db
from .regions import (
    city_display_name,
    city_scope_label,
    normalize_name,
    region_aliases,
    short_region_name,
    split_region_label,
)
from .rules import RISK_LEVELS, StoreRisk


MATCH_FIELD_LABELS = {
    "region": "区域标签前缀",
    "manager": "区域经理姓名前缀",
    "supervisor": "店长姓名前缀",
    "store_code": "门店编码前缀",
    "any": "任意字段前缀",
}


@dataclass(frozen=True)
class Recipient:
    id: int
    prefix: str
    display_name: str
    match_field: str
    open_id: str = ""


@dataclass
class RecipientGroup:
    key: str
    display_name: str
    open_id: str = ""
    open_ids: list[str] = field(default_factory=list)
    manager_names: list[str] = field(default_factory=list)
    risks: list[StoreRisk] = field(default_factory=list)
    region: str = ""
    city: str = ""
    macro: str = ""

    @property
    def max_level(self) -> str:
        if not self.risks:
            return "normal"
        return max((risk.level for risk in self.risks), key=lambda level: RISK_LEVELS.get(level, 0))

    @property
    def max_score(self) -> int:
        return max((risk.score for risk in self.risks), default=0)

    @property
    def counts(self) -> dict[str, int]:
        counts = {"severe": 0, "high": 0, "medium": 0, "low": 0, "normal": 0}
        for risk in self.risks:
            counts[risk.level] = counts.get(risk.level, 0) + 1
        return counts


def load_recipients(conn) -> list[Recipient]:
    rows = db.fetch_all(
        conn,
        "SELECT id, prefix, display_name, match_field, open_id FROM push_recipients "
        "WHERE enabled = 1 ORDER BY id",
    )
    recipients = [
        Recipient(
            id=int(row["id"]),
            prefix=str(row["prefix"] or "").strip(),
            display_name=str(row["display_name"] or "").strip(),
            match_field=str(row["match_field"] or "region"),
            open_id=str(row["open_id"] or "").strip(),
        )
        for row in rows
    ]
    return sorted([item for item in recipients if item.prefix], key=lambda item: (-len(item.prefix), item.id))


def _values_for_field(risk: StoreRisk, match_field: str) -> list[str]:
    if match_field == "region":
        return [risk.region]
    if match_field == "manager":
        return [risk.manager_name]
    if match_field == "supervisor":
        return [risk.supervisor_name]
    if match_field == "store_code":
        return [risk.store_code]
    return [risk.region, risk.manager_name, risk.supervisor_name, risk.store_code]


def match_recipient(risk: StoreRisk, recipients: Iterable[Recipient]) -> Recipient | None:
    ordered = sorted(recipients, key=lambda item: (-len(item.prefix), item.id))
    for recipient in ordered:
        values = _values_for_field(risk, recipient.match_field)
        if any(value and value.startswith(recipient.prefix) for value in values):
            return recipient
    return None


def _group_for_region(region: str, risk_list: list[StoreRisk], recipients: list[Recipient]) -> RecipientGroup:
    first = risk_list[0]
    recipient = match_recipient(first, recipients)
    if recipient is not None:
        display_name = recipient.display_name or recipient.prefix
        open_id = recipient.open_id
    else:
        display_name = short_region_name(region) or first.manager_name or "未分配区域"
        open_id = first.manager_open_id
    return RecipientGroup(
        key=f"region:{region or display_name}",
        display_name=display_name,
        open_id=open_id,
        open_ids=[open_id] if open_id else [],
        manager_names=[] if open_id else ([display_name] if display_name else []),
        risks=list(risk_list),
        region=region or display_name,
        city=split_region_label(region).city,
        macro=split_region_label(region).macro,
    )


def group_risks(
    conn,
    risks: Iterable[StoreRisk],
    include_low: bool = True,
    include_normal: bool = False,
) -> list[RecipientGroup]:
    """按城市聚合门店。

    include_normal=False 用于实时告警等只关注异常的场景；日报会传入 True，
    保证所有城市和所有启用门店都出现在当天日报中，包括全正常城市。
    """
    recipients = load_recipients(conn)
    grouped: dict[str, list[StoreRisk]] = {}
    for risk in risks:
        if (risk.level == "normal" or risk.score <= 0) and not include_normal:
            continue
        if risk.level == "low" and not include_low:
            continue
        region = risk.region.strip() or "未分区"
        scope = city_scope_label(region) or region
        grouped.setdefault(scope, []).append(risk)

    groups = [
        _group_for_city(scope, city_risks, recipients)
        for scope, city_risks in grouped.items()
    ]

    result = groups
    for group in result:
        group.risks.sort(key=lambda risk: (-RISK_LEVELS.get(risk.level, 0), -risk.score, risk.store_id))
    result.sort(key=lambda group: (-RISK_LEVELS.get(group.max_level, 0), -group.max_score, group.region))
    return result


def _group_for_city(scope: str, risk_list: list[StoreRisk], recipients: list[Recipient]) -> RecipientGroup:
    parts = split_region_label(scope)
    matched: list[Recipient] = []
    for recipient in recipients:
        if recipient.match_field != "region":
            continue
        recipient_parts = split_region_label(recipient.prefix)
        if (
            recipient_parts.macro == parts.macro
            and recipient_parts.province == parts.province
            and recipient_parts.city == parts.city
        ):
            matched.append(recipient)
    open_ids: list[str] = []
    manager_names: list[str] = []
    for recipient in matched:
        if recipient.open_id and recipient.open_id not in open_ids:
            open_ids.append(recipient.open_id)
        elif not recipient.open_id and recipient.display_name and recipient.display_name not in manager_names:
            manager_names.append(recipient.display_name)
    if not matched:
        for risk in risk_list:
            if risk.manager_open_id and risk.manager_open_id not in open_ids:
                open_ids.append(risk.manager_open_id)
            elif not risk.manager_open_id and risk.manager_name and risk.manager_name not in manager_names:
                manager_names.append(risk.manager_name)
    return RecipientGroup(
        key=f"city:{scope or city_display_name(scope)}",
        display_name=city_display_name(scope) or scope,
        open_id=open_ids[0] if open_ids else "",
        open_ids=open_ids,
        manager_names=manager_names,
        risks=list(risk_list),
        region=scope,
        city=parts.city,
        macro=parts.macro,
    )


def group_for_single_risk(risk: StoreRisk, recipients: list[Recipient]) -> RecipientGroup:
    return _group_for_region(risk.region.strip() or "未分区", [risk], recipients)


def group_quiet_risks(conn, risks: Iterable[StoreRisk]) -> list[RecipientGroup]:
    """静默时段汇总按门店所属区聚合，每个区一张卡片并 @ 该区区域经理。"""
    recipients = load_recipients(conn)
    grouped: dict[str, list[StoreRisk]] = {}
    for risk in risks:
        if risk.level == "normal" or risk.score <= 0:
            continue
        region = risk.region.strip() or "未分区"
        grouped.setdefault(region, []).append(risk)
    groups = [
        _group_for_region(region, region_risks, recipients)
        for region, region_risks in grouped.items()
    ]
    for group in groups:
        group.risks.sort(key=lambda risk: (-RISK_LEVELS.get(risk.level, 0), -risk.score, risk.store_id))
    groups.sort(key=lambda group: (-RISK_LEVELS.get(group.max_level, 0), -group.max_score, group.region))
    return groups


def match_group_members_to_recipients(
    recipient_rows: Iterable[dict[str, Any]],
    members: Iterable[dict[str, Any]],
) -> list[tuple[int, str, str]]:
    """按区域标签别名匹配群成员，返回 (负责人记录 ID, 群昵称, open_id)。"""
    normalized_members: list[tuple[str, str, str]] = []
    for member in members:
        name = str(member.get("name") or "").strip()
        raw_member_id = str(member.get("member_id") or "").strip()
        open_id = str(
            member.get("open_id")
            or (
                raw_member_id
                if member.get("id_type") == "open_id" or raw_member_id.startswith("ou_")
                else ""
            )
            or ""
        ).strip()
        if name and open_id:
            normalized_members.append((normalize_name(name), name, open_id))

    matches: list[tuple[int, str, str]] = []
    for row in recipient_rows:
        if str(row.get("match_field") or "region") != "region":
            continue
        aliases = sorted(region_aliases(row.get("prefix")), key=len, reverse=True)
        if not aliases:
            continue
        selected: tuple[str, str, str] | None = None
        for alias in aliases:
            exact = [item for item in normalized_members if item[0] == alias]
            if exact:
                selected = exact[0]
                break
            containing = [item for item in normalized_members if alias in item[0]]
            if len(containing) == 1:
                selected = containing[0]
                break
        if selected is not None:
            _, name, open_id = selected
            matches.append((int(row["id"]), name, open_id))
    return matches


def store_group_members(conn, chat_id: str, members: Iterable[dict[str, Any]]) -> int:
    """把一次群成员同步结果写入本地目录，供后台查看和手动绑定。"""
    db.execute(conn, "DELETE FROM feishu_group_members WHERE chat_id = %s", (chat_id,))
    unique: dict[str, dict[str, Any]] = {}
    for member in members:
        member_id = str(member.get("member_id") or "").strip()
        if not member_id:
            continue
        id_type = str(member.get("id_type") or "open_id").strip() or "open_id"
        key = f"{id_type}:{member_id}"
        unique[key] = member
    rows = [
        (
            chat_id,
            key,
            str(member.get("id_type") or "open_id"),
            str(member.get("member_id") or ""),
            str(member.get("open_id") or ""),
            str(member.get("user_id") or ""),
            str(member.get("name") or ""),
            json.dumps(member, ensure_ascii=False),
        )
        for key, member in unique.items()
    ]
    return db.insert_rows(
        conn,
        "feishu_group_members",
        ("chat_id", "member_key", "id_type", "member_id", "open_id", "user_id", "name", "raw_json"),
        rows,
    )


def sync_group_members(conn, chat_id: str, members: Iterable[dict[str, Any]]) -> dict[str, Any]:
    member_list = list(members)
    stored = store_group_members(conn, chat_id, member_list)
    recipient_rows = db.fetch_all(conn, "SELECT * FROM push_recipients ORDER BY id")
    matches = match_group_members_to_recipients(recipient_rows, member_list)
    existing_open_ids = {
        int(row["id"]): str(row.get("open_id") or "").strip()
        for row in recipient_rows
    }
    updated = 0
    for recipient_id, _name, open_id in matches:
        if existing_open_ids.get(recipient_id):
            continue
        db.execute(
            conn,
            "UPDATE push_recipients SET open_id = %s WHERE id = %s",
            (open_id, recipient_id),
        )
        updated += 1
    matched_ids = {recipient_id for recipient_id, _name, _open_id in matches}
    missing = [
        row
        for row in recipient_rows
        if str(row.get("match_field") or "region") == "region"
        and bool(row.get("enabled"))
        and not str(row.get("open_id") or "").strip()
        and int(row["id"]) not in matched_ids
    ]
    return {
        "members": len(member_list),
        "members_with_open_id": sum(1 for member in member_list if str(member.get("open_id") or "").strip()),
        "stored": stored,
        "matched": len(matches),
        "updated": updated,
        "missing_regions": [str(row.get("display_name") or row.get("prefix") or "") for row in missing],
    }


def load_group_members(conn, chat_id: str) -> list[dict[str, Any]]:
    if not chat_id:
        return []
    return db.fetch_all(
        conn,
        "SELECT * FROM feishu_group_members WHERE chat_id = %s ORDER BY name, id",
        (chat_id,),
    )
