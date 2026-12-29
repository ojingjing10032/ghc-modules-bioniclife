from __future__ import annotations

import json
import math


def _is_plain_object(value) -> bool:
    return isinstance(value, dict)


def _deep_equal(a, b) -> bool:
    if type(a) is not type(b):
        numeric = (int, float)
        if not (isinstance(a, numeric) and isinstance(b, numeric) and not isinstance(a, bool) and not isinstance(b, bool)):
            return False
    if isinstance(a, dict):
        if len(a) != len(b) or set(a.keys()) != set(b.keys()):
            return False
        return all(_deep_equal(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_deep_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and math.isnan(a) and isinstance(b, float) and math.isnan(b):
        return True
    return a == b


def _item_key(item) -> str:
    if isinstance(item, dict) and isinstance(item.get("id"), str):
        return f"id:{item.get('platform', '')}:{item.get('id')}"
    return "v:" + json.dumps(item, ensure_ascii=False, separators=(",", ":"))


def _unique_keys(lists) -> list[str]:
    keys: list[str] = []
    for items in lists:
        for item in items:
            key = _item_key(item)
            if key not in keys:
                keys.append(key)
    return keys


def _merge_array(base, ours, theirs):
    base_list = base if isinstance(base, list) else []
    base_map = {_item_key(item): item for item in base_list}
    ours_map = {_item_key(item): item for item in ours}
    theirs_map = {_item_key(item): item for item in theirs}
    out = []
    for key in _unique_keys([theirs, ours, base_list]):
        has_base = key in base_map
        has_ours = key in ours_map
        has_theirs = key in theirs_map
        if not has_ours and not has_theirs:
            continue
        if not has_ours:
            if not has_base or not _deep_equal(theirs_map[key], base_map[key]):
                out.append(theirs_map[key])
            continue
        if not has_theirs:
            if not has_base or not _deep_equal(ours_map[key], base_map[key]):
                out.append(ours_map[key])
            continue
        out.append(_merge_value(base_map.get(key), ours_map[key], theirs_map[key]))
    return out


def _merge_value(base, ours, theirs):
    if _deep_equal(ours, theirs):
        return ours
    if _deep_equal(ours, base):
        return theirs
    if _deep_equal(theirs, base):
        return ours
    if _is_plain_object(ours) and _is_plain_object(theirs) and (base is None or _is_plain_object(base)):
        base_obj = base if isinstance(base, dict) else {}
        keys: list[str] = []
        for source in (theirs, ours, base_obj):
            for key in source.keys():
                if key not in keys:
                    keys.append(key)
        out = {}
        for key in keys:
            has_ours = key in ours
            has_theirs = key in theirs
            has_base = key in base_obj
            if not has_ours and not has_theirs:
                continue
            if not has_ours:
                if not has_base or not _deep_equal(theirs[key], base_obj[key]):
                    out[key] = theirs[key]
                continue
            if not has_theirs:
                if not has_base or not _deep_equal(ours[key], base_obj[key]):
                    out[key] = ours[key]
                continue
            out[key] = _merge_value(base_obj.get(key), ours[key], theirs[key])
        return out
    if isinstance(ours, list) and isinstance(theirs, list) and (base is None or isinstance(base, list)):
        return _merge_array(base, ours, theirs)
    return theirs


def merge_json_3(base_text: str, ours_text: str, theirs_text: str):
    try:
        base = json.loads(base_text) if base_text and base_text.strip() else None
    except ValueError:
        return False, None
    try:
        ours = json.loads(ours_text)
    except ValueError:
        return False, None
    try:
        theirs = json.loads(theirs_text)
    except ValueError:
        return False, None
    return True, _merge_value(base, ours, theirs)


def stringify_json_like(value, original_text: str) -> str:
    eol = "\r\n" if "\r\n" in str(original_text or "") else "\n"
    text = json.dumps(value, ensure_ascii=False, indent=2)
    return text.replace("\n", eol) + eol
