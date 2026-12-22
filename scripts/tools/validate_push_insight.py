#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

FORBIDDEN = ("待办", "生成时间", "数据为模拟数据", "实时告警已按", "同一异常不会重复推送")


def validate(payload: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["结果必须是 JSON 对象"]
    for key in ("region_summary", "complaint_summary", "stores"):
        if key not in payload:
            errors.append(f"缺少字段：{key}")
    for key in ("region_summary", "complaint_summary"):
        if not isinstance(payload.get(key), str) or not str(payload.get(key)).strip():
            errors.append(f"{key} 必须是非空字符串")
    stores = payload.get("stores")
    if not isinstance(stores, list):
        errors.append("stores 必须是数组")
    else:
        for index, item in enumerate(stores):
            if not isinstance(item, dict):
                errors.append(f"stores[{index}] 必须是对象")
                continue
            if not isinstance(item.get("store_id"), int):
                errors.append(f"stores[{index}].store_id 必须是整数")
            advice = item.get("advice")
            if not isinstance(advice, list) or not 1 <= len(advice) <= 3:
                errors.append(f"stores[{index}].advice 必须包含 1–3 条建议")
            elif any(not isinstance(text, str) or not text.strip() for text in advice):
                errors.append(f"stores[{index}].advice 不能包含空建议")
    text = json.dumps(payload, ensure_ascii=False)
    for word in FORBIDDEN:
        if word in text:
            errors.append(f"包含禁止文案：{word}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 PushInsight JSON")
    parser.add_argument("file", nargs="?", help="JSON 文件；留空从 stdin 读取")
    args = parser.parse_args()
    raw = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        print(f"FAIL: JSON 无法解析：{exc}", file=sys.stderr)
        return 1
    errors = validate(payload)
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(f"OK: {len(payload['stores'])} 家门店")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
