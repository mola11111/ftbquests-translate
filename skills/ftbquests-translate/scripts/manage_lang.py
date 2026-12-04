#!/usr/bin/env python3
"""
마인크래프트 모드팩 & FTB Quests 통합 언어 파일 추출·병합·리소스팩 빌드·검증 도구.

단일 파일 모드:
  python manage_lang.py extract  [--input en_us.snbt] [--map keys_map.json] [--out to_translate.txt] [--existing ko_kr.json]
  python manage_lang.py merge    [--translated translated.txt] [--map keys_map.json] [--out ko_kr.snbt] [--locale ko_kr]
  python manage_lang.py validate [--input en_us.snbt] [--out ko_kr.snbt] [--to-translate to_translate.txt] [--translated translated.txt]

모드팩/다중 모드팩 오케스트레이션 모드:
  python manage_lang.py prepare-pack  --report _mc_translate_tmp/scan_report.json --scope resourcepack [--workdir _mc_translate_tmp] [--batch-size 250]
  python manage_lang.py build-pack    --workdir _mc_translate_tmp [--zip]
  python manage_lang.py validate-pack --workdir _mc_translate_tmp
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# 공통 필터링 및 판별 유틸리티
# ---------------------------------------------------------------------------

_NUMBER_ONLY_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)*$")
_CONTROL_TAG_ONLY_RE = re.compile(r"^\{[^{}]+\}$")
_HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3131-\u318e]")
_PRINTF_RE = re.compile(r"%(?:\d+\$)?[-+# 0,(]*(?:\d+)?(?:\.\d+)?[a-zA-Z%]")
_TRANSLATED_LINE_RE = re.compile(r"^\[(\d+)\] ?(.*)$")


def should_skip(text: str) -> bool:
    """빈 문자열, 숫자만 있는 문자열, 단독 제어 태그({@pagebreak} 등)는 번역 제외."""
    if not isinstance(text, str):
        return True
    stripped = text.strip()
    if not stripped:
        return True
    if _NUMBER_ONLY_RE.match(stripped):
        return True
    if _CONTROL_TAG_ONLY_RE.match(stripped):
        return True
    return False


def is_actually_translated(en_val: str, loc_val: str | None, locale: str) -> bool:
    """단순 영문 복붙이 아닌 실제 번역 여부 판별."""
    if not loc_val or not isinstance(loc_val, str):
        return False
    loc_s = loc_val.strip()
    en_s = en_val.strip()
    if not loc_s:
        return False
    if locale.startswith("ko") and _HANGUL_RE.search(loc_s):
        return True
    if loc_s != en_s and not locale.startswith("en"):
        return True
    if not re.search(r"[A-Za-z]{3,}", en_s):
        return True
    return False


def parse_json_lenient(raw_bytes: bytes) -> dict[str, str]:
    """UTF-8(BOM 포함) 및 느슨한 JSON(끝 쉼표)을 안전하게 파싱."""
    text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        cleaned = re.sub(r",(\s*[}\]])", r"\1", text)
        data = json.loads(cleaned)
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str)}


def parse_legacy_lang(raw_bytes: bytes) -> dict[str, str]:
    """1.12.2 이하 .lang (key=value) 형식 파싱."""
    result: dict[str, str] = {}
    for line in raw_bytes.decode("utf-8-sig", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        result[k.strip()] = v.strip()
    return result


# ---------------------------------------------------------------------------
# SNBT 문자열 이스케이프 / 언이스케이프 및 파서 / 직렬화
# ---------------------------------------------------------------------------

def unescape_snbt_string(raw: str) -> str:
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt == '"':
                out.append('"')
            elif nxt == "\\":
                out.append("\\")
            elif nxt == "n":
                out.append("\n")
            elif nxt == "r":
                out.append("\r")
            elif nxt == "t":
                out.append("\t")
            else:
                out.append("\\")
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def escape_snbt_string(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _extract_quoted_content(token: str) -> str:
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return unescape_snbt_string(token[1:-1])
    raise ValueError(f"유효한 큰따옴표 문자열이 아닙니다: {token!r}")


_SNBT_KEY_VAL_RE = re.compile(r'^\t([A-Za-z0-9_.\-]+|"[^"]+"):\s*(.+)$')


def parse_snbt(path: Path) -> list[dict[str, Any]]:
    """FTB Quests SNBT 언어 파일을 순서와 형식을 보존하여 파싱."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    entries: list[dict[str, Any]] = []

    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped in ("{", "}"):
            i += 1
            continue

        m = _SNBT_KEY_VAL_RE.match(line)
        if not m:
            raise ValueError(f"SNBT 파싱 오류 ({path.name}:{i + 1}): {line!r}")

        key, val_part = m.group(1), m.group(2).strip()

        if val_part == "[":
            items: list[str] = []
            i += 1
            while i < total:
                item_line = lines[i].strip()
                if item_line == "]":
                    break
                if item_line.endswith(","):
                    item_line = item_line[:-1].rstrip()
                items.append(_extract_quoted_content(item_line))
                i += 1
            entries.append(
                {
                    "key": key,
                    "type": "list",
                    "multiline": True,
                    "values": items,
                }
            )
        elif val_part.startswith("[") and val_part.endswith("]"):
            inner = val_part[1:-1].strip()
            items = [] if not inner else _parse_inline_snbt_string_list(inner)
            entries.append(
                {
                    "key": key,
                    "type": "list",
                    "multiline": False,
                    "values": items,
                }
            )
        elif val_part.startswith('"') and val_part.endswith('"'):
            entries.append(
                {
                    "key": key,
                    "type": "str",
                    "value": _extract_quoted_content(val_part),
                }
            )
        else:
            raise ValueError(f"지원하지 않는 SNBT 값 형식 ({path.name}:{i + 1}): {val_part!r}")

        i += 1

    return entries


def _parse_inline_snbt_string_list(inner: str) -> list[str]:
    items: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        while i < n and inner[i] in " \t,":
            i += 1
        if i >= n:
            break
        if inner[i] != '"':
            raise ValueError(f"인라인 리스트 파싱 오류: {inner!r}")
        i += 1
        buf: list[str] = []
        while i < n:
            ch = inner[i]
            if ch == "\\" and i + 1 < n:
                buf.append(ch)
                buf.append(inner[i + 1])
                i += 2
            elif ch == '"':
                i += 1
                break
            else:
                buf.append(ch)
                i += 1
        items.append(unescape_snbt_string("".join(buf)))
    return items


def dump_snbt(entries: list[dict[str, Any]]) -> str:
    out_lines: list[str] = ["{"]
    for entry in entries:
        key = entry["key"]
        if entry["type"] == "str":
            escaped = escape_snbt_string(entry["value"])
            out_lines.append(f'\t{key}: "{escaped}"')
        elif entry["type"] == "list":
            values: list[str] = entry["values"]
            if entry.get("multiline", False):
                out_lines.append(f"\t{key}: [")
                for v in values:
                    out_lines.append(f'\t\t"{escape_snbt_string(v)}"')
                out_lines.append("\t]")
            else:
                joined = ", ".join(f'"{escape_snbt_string(v)}"' for v in values)
                out_lines.append(f"\t{key}: [{joined}]")
    out_lines.append("}")
    return "\n".join(out_lines) + "\n"


# ---------------------------------------------------------------------------
# 한 줄 인코딩/디코딩
# ---------------------------------------------------------------------------

def encode_line_text(text: str) -> str:
    return text.replace("\\n", "\\\\n").replace("\r\n", "\n").replace("\n", "\\n")


def decode_line_text(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i : i + 3] == "\\\\n":
            out.append("\\n")
            i += 3
        elif text[i : i + 2] == "\\n":
            out.append("\n")
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def load_translated_lines(translated_path: Path) -> dict[int, str]:
    translations: dict[int, str] = {}
    for line_no, raw_line in enumerate(
        translated_path.read_text(encoding="utf-8-sig").splitlines(), start=1
    ):
        if not raw_line.strip():
            continue
        m = _TRANSLATED_LINE_RE.match(raw_line)
        if not m:
            print(f"[경고] {translated_path}:{line_no} 형식이 '[번호] 내용'과 달라 무시됨: {raw_line[:60]!r}")
            continue
        tid = int(m.group(1))
        translations[tid] = decode_line_text(m.group(2))
    return translations


# ---------------------------------------------------------------------------
# 단일 파일 모드: extract / merge / validate
# ---------------------------------------------------------------------------

def resolve_default_input() -> Path:
    for candidate in (Path("en_us.json"), Path("en_us.snbt")):
        if candidate.exists():
            return candidate
    raise FileNotFoundError("현재 폴더에서 en_us.json 또는 en_us.snbt 파일을 찾을 수 없습니다.")


def run_extract(
    input_path: Path,
    map_path: Path,
    out_txt_path: Path,
    existing_path: Path | None = None,
    locale: str = "ko_kr",
) -> None:
    ext = input_path.suffix.lower()
    if ext not in (".json", ".snbt"):
        raise ValueError(f"지원하지 않는 파일 형식입니다: {input_path.name} (.json 또는 .snbt만 지원)")

    existing_json: dict[str, str] = {}
    if existing_path and existing_path.exists() and ext == ".json":
        existing_json = parse_json_lenient(existing_path.read_bytes())

    to_translate: list[tuple[int, str]] = []
    next_id = 1
    skipped_count = 0
    reused_count = 0

    def register_text(text: str, key_hint: str | None = None) -> dict[str, Any]:
        nonlocal next_id, skipped_count, reused_count
        if should_skip(text):
            skipped_count += 1
            return {"id": None, "original": text}
        if key_hint and key_hint in existing_json and is_actually_translated(text, existing_json[key_hint], locale):
            reused_count += 1
            return {"id": None, "original": existing_json[key_hint], "reused": True}
        tid = next_id
        next_id += 1
        to_translate.append((tid, text))
        return {"id": tid, "original": text}

    if ext == ".snbt":
        parsed = parse_snbt(input_path)
        mapped_entries: list[dict[str, Any]] = []
        for entry in parsed:
            if entry["type"] == "str":
                mapped_entries.append(
                    {"key": entry["key"], "type": "str", "item": register_text(entry["value"])}
                )
            elif entry["type"] == "list":
                mapped_entries.append(
                    {
                        "key": entry["key"],
                        "type": "list",
                        "multiline": entry["multiline"],
                        "items": [register_text(v) for v in entry["values"]],
                    }
                )
        keys_map: dict[str, Any] = {
            "format": "snbt",
            "source_file": str(input_path),
            "entries": mapped_entries,
        }
    else:
        raw_json = json.loads(input_path.read_text(encoding="utf-8-sig"))

        def transform_json(node: Any, key_hint: str | None = None) -> Any:
            if isinstance(node, str):
                return {"__lang_item__": True, **register_text(node, key_hint=key_hint)}
            if isinstance(node, list):
                return [transform_json(v) for v in node]
            if isinstance(node, dict):
                return {k: transform_json(v, key_hint=k if isinstance(v, str) else None) for k, v in node.items()}
            return node

        keys_map = {
            "format": "json",
            "source_file": str(input_path),
            "structure": transform_json(raw_json),
        }

    map_path.parent.mkdir(parents=True, exist_ok=True)
    out_txt_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(keys_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    width = max(4, len(str(len(to_translate))))
    txt_lines = [f"[{tid:0{width}d}] {encode_line_text(text)}" for tid, text in to_translate]
    out_txt_path.write_text("\n".join(txt_lines) + ("\n" if txt_lines else ""), encoding="utf-8")

    print("[extract 완료]")
    print(f"  - 원본 파일: {input_path} ({ext[1:].upper()})")
    print(f"  - 번역 대상: {len(to_translate)}개 -> {out_txt_path}")
    print(f"  - 제외(원문 유지): {skipped_count}개, 기존 번역 재사용: {reused_count}개")
    print(f"  - 키 매핑 저장: {map_path}")


def run_merge(
    translated_path: Path,
    map_path: Path,
    out_path: Path | None,
    locale: str = "ko_kr",
) -> None:
    if not map_path.exists():
        raise FileNotFoundError(f"매핑 파일을 찾을 수 없습니다: {map_path}")
    if not translated_path.exists():
        raise FileNotFoundError(f"번역 파일을 찾을 수 없습니다: {translated_path}")

    keys_map = json.loads(map_path.read_text(encoding="utf-8-sig"))
    fmt = keys_map.get("format", "json")
    translations = load_translated_lines(translated_path)

    if out_path is None:
        out_path = Path(f"{locale}.{fmt}")

    matched = 0
    missing_ids: list[int] = []
    preserved = 0

    def resolve_item(item: dict[str, Any]) -> str:
        nonlocal matched, preserved
        tid = item["id"]
        original: str = item["original"]
        if tid is None:
            preserved += 1
            return original
        translated = translations.get(tid)
        if translated is None or (translated == "" and original != ""):
            missing_ids.append(tid)
            return original
        matched += 1
        return translated

    if fmt == "snbt":
        rebuilt_entries: list[dict[str, Any]] = []
        for entry in keys_map["entries"]:
            if entry["type"] == "str":
                rebuilt_entries.append(
                    {"key": entry["key"], "type": "str", "value": resolve_item(entry["item"])}
                )
            elif entry["type"] == "list":
                rebuilt_entries.append(
                    {
                        "key": entry["key"],
                        "type": "list",
                        "multiline": entry.get("multiline", False),
                        "values": [resolve_item(it) for it in entry["items"]],
                    }
                )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(dump_snbt(rebuilt_entries), encoding="utf-8")
    else:
        def rebuild_json(node: Any) -> Any:
            if isinstance(node, dict):
                if node.get("__lang_item__") is True:
                    return resolve_item(node)
                return {k: rebuild_json(v) for k, v in node.items()}
            if isinstance(node, list):
                return [rebuild_json(v) for v in node]
            return node

        rebuilt_json = rebuild_json(keys_map["structure"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(rebuilt_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("[merge 완료]")
    print(f"  - 생성 파일: {out_path} ({fmt.upper()})")
    print(f"  - 번역 적용: {matched}개, 제외/재사용 유지: {preserved}개")
    if missing_ids:
        preview = ", ".join(f"[{i:04d}]" for i in missing_ids[:10])
        suffix = f" 외 {len(missing_ids) - 10}개" if len(missing_ids) > 10 else ""
        print(f"  - 누락되어 원문 유지됨 ({len(missing_ids)}개): {preview}{suffix}")
    else:
        print("  - 누락된 번호 없음 (100% 매칭)")


def _check_placeholders(en_text: str, tr_text: str) -> bool:
    """printf 플레이스홀더(%s, %1$s, %d 등) 개수 일치 확인."""
    en_ph = sorted(_PRINTF_RE.findall(en_text))
    tr_ph = sorted(_PRINTF_RE.findall(tr_text))
    return en_ph == tr_ph


def validate_single_pair(
    input_path: Path,
    out_path: Path,
    to_translate_path: Path | None = None,
    translated_path: Path | None = None,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if to_translate_path and translated_path and to_translate_path.exists() and translated_path.exists():
        orig_lines = to_translate_path.read_text(encoding="utf-8-sig").splitlines()
        trans_lines = translated_path.read_text(encoding="utf-8-sig").splitlines()

        if len(orig_lines) != len(trans_lines):
            errors.append(
                f"번역 텍스트 줄 수 불일치: to_translate={len(orig_lines)}, translated={len(trans_lines)}"
            )

        trans_map: dict[int, str] = {}
        for line_no, raw in enumerate(trans_lines, 1):
            m = _TRANSLATED_LINE_RE.match(raw)
            if not m:
                errors.append(f"{translated_path.name}:{line_no} 번호 형식 오류: {raw[:60]!r}")
                continue
            tid = int(m.group(1))
            if tid in trans_map:
                errors.append(f"{translated_path.name}:{line_no} 중복 번호 [{tid:04d}]")
            trans_map[tid] = m.group(2)

        for raw in orig_lines:
            m = _TRANSLATED_LINE_RE.match(raw)
            if not m:
                continue
            tid = int(m.group(1))
            orig_val = m.group(2)
            if tid not in trans_map:
                errors.append(f"번역 누락 번호: [{tid:04d}]")
            else:
                t_val = trans_map[tid]
                if not t_val.strip():
                    errors.append(f"빈 번역문: [{tid:04d}]")
                if orig_val.startswith(" ") and not t_val.startswith(" "):
                    warnings.append(f"[{tid:04d}] 앞 공백 누락 가능: orig={orig_val[:30]!r}")
                if not _check_placeholders(orig_val, t_val):
                    warnings.append(f"[{tid:04d}] 플레이스홀더(%s 등) 불일치 가능")

    ext = input_path.suffix.lower()
    if not out_path.exists():
        errors.append(f"출력 파일이 존재하지 않습니다: {out_path}")
    elif ext == ".snbt":
        en_lines = input_path.read_text(encoding="utf-8-sig").splitlines()
        out_lines = out_path.read_text(encoding="utf-8-sig").splitlines()
        if len(en_lines) != len(out_lines):
            errors.append(f"SNBT 줄 수 불일치: 원본={len(en_lines)}, 결과={len(out_lines)}")
        if not out_lines or out_lines[0] != "{" or out_lines[-1] != "}":
            errors.append("SNBT 최상위 중괄호({ ... }) 구조 오류")

        try:
            en_entries = parse_snbt(input_path)
            out_entries = parse_snbt(out_path)
        except Exception as exc:
            errors.append(f"SNBT 파싱 실패: {exc}")
            en_entries, out_entries = [], []

        if en_entries and out_entries:
            if len(en_entries) != len(out_entries):
                errors.append(f"SNBT 키 개수 불일치: 원본={len(en_entries)}, 결과={len(out_entries)}")
            for i, (e, k) in enumerate(zip(en_entries, out_entries)):
                if e["key"] != k["key"]:
                    errors.append(f"키 순서 불일치 ({i}): {e['key']} != {k['key']}")
                    break
                if e["type"] != k["type"]:
                    errors.append(f"값 타입 불일치 ({e['key']}): {e['type']} != {k['type']}")
                if e["type"] == "list":
                    if len(e["values"]) != len(k["values"]):
                        errors.append(f"리스트 길이 불일치 ({e['key']})")
                    for ev, kv in zip(e["values"], k["values"]):
                        if should_skip(ev) and ev != kv:
                            errors.append(f"제외 항목 변형 ({e['key']}): {ev!r} -> {kv!r}")

        for lineno, line in enumerate(out_lines, 1):
            s = line.strip()
            if s in ("{", "}", "]"):
                continue
            try:
                if s.startswith('"'):
                    json.loads(s)
                else:
                    _, val = s.split(":", 1)
                    val = val.strip()
                    if val != "[":
                        json.loads(val)
            except Exception as exc:
                errors.append(f"{out_path.name}:{lineno} 문자열 문법 오류: {exc}")
    elif ext == ".json":
        try:
            en_obj = json.loads(input_path.read_text(encoding="utf-8-sig"))
            out_obj = json.loads(out_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            errors.append(f"JSON 파싱 실패: {exc}")
        else:
            if isinstance(en_obj, dict) and isinstance(out_obj, dict):
                if list(en_obj.keys()) != list(out_obj.keys()):
                    errors.append("JSON 키 목록 또는 순서가 원본과 다릅니다.")
            elif type(en_obj) is not type(out_obj):
                errors.append(f"JSON 최상위 타입 불일치: {type(en_obj).__name__} != {type(out_obj).__name__}")

    return errors, warnings


# ---------------------------------------------------------------------------
# 모드팩/다중 모드팩 오케스트레이션: prepare-pack / build-pack / validate-pack
# ---------------------------------------------------------------------------

def _sanitize_pack_dirname(name: str, locale: str) -> str:
    safe = re.sub(r'[<>:"/\\|?*]+', "_", name).strip()
    return f"{safe}_{locale}_patch"


def run_prepare_pack(
    report_path: Path,
    scope: str,
    workdir: Path,
    batch_size: int,
    mod_filter: set[str] | None = None,
) -> None:
    """scan_report.json을 바탕으로 선택된 범위(quests / loose / resourcepack)의 배치 파일 생성."""
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    locale: str = report.get("locale", "ko_kr")

    batches_dir = workdir / "batches"
    translated_dir = workdir / "translated"
    batches_dir.mkdir(parents=True, exist_ok=True)
    translated_dir.mkdir(parents=True, exist_ok=True)

    # 통합 용어집 시드 병합
    merged_glossary: dict[str, str] = {}
    for mp in report["modpacks"]:
        merged_glossary.update(mp.get("glossary_seed", {}))
    glossary_path = workdir / "glossary.json"
    glossary_path.write_text(
        json.dumps(merged_glossary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 모든 번역 유닛 수집: 각 유닛은 (modpack_idx, target_meta, items_to_translate)
    # 글로벌 순번 대신 배치별 [0001]..[0NNN] 번호를 부여하면 병렬 워커가 독립적으로 작업 가능!
    targets_manifest: list[dict[str, Any]] = []
    # 각 항목: {"target_idx": int, "item_ref": ..., "text": str, "context": str}
    all_units: list[dict[str, Any]] = []

    for mp_idx, mp in enumerate(report["modpacks"]):
        mp_root = Path(mp["root"])

        # 1) FTB Quests (모든 스코프에 포함)
        for q in mp.get("quests", []):
            src_path = mp_root / q["source"]
            tgt_path = mp_root / q["target"]
            if not src_path.exists():
                continue
            target_idx = len(targets_manifest)
            q_fmt = q["format"]
            unit_items: list[tuple[str, str]] = []  # (key_hint, text)

            if q_fmt == "snbt":
                parsed = parse_snbt(src_path)
                mapped_entries: list[dict[str, Any]] = []
                local_slot = 0
                for entry in parsed:
                    if entry["type"] == "str":
                        val = entry["value"]
                        if should_skip(val):
                            mapped_entries.append(
                                {"key": entry["key"], "type": "str", "item": {"slot": None, "original": val}}
                            )
                        else:
                            mapped_entries.append(
                                {"key": entry["key"], "type": "str", "item": {"slot": local_slot, "original": val}}
                            )
                            unit_items.append((entry["key"], val))
                            local_slot += 1
                    elif entry["type"] == "list":
                        mapped_list = []
                        for v in entry["values"]:
                            if should_skip(v):
                                mapped_list.append({"slot": None, "original": v})
                            else:
                                mapped_list.append({"slot": local_slot, "original": v})
                                unit_items.append((entry["key"], v))
                                local_slot += 1
                        mapped_entries.append(
                            {
                                "key": entry["key"],
                                "type": "list",
                                "multiline": entry["multiline"],
                                "items": mapped_list,
                            }
                        )
                targets_manifest.append(
                    {
                        "target_idx": target_idx,
                        "modpack_idx": mp_idx,
                        "modpack_name": mp["modpack_name"],
                        "kind": "quest",
                        "format": "snbt",
                        "source_path": str(src_path),
                        "output_path": str(tgt_path),
                        "entries": mapped_entries,
                    }
                )
            else:
                raw_json = json.loads(src_path.read_text(encoding="utf-8-sig"))
                local_slot = 0

                def map_q_json(node: Any, k_hint: str = "") -> Any:
                    nonlocal local_slot
                    if isinstance(node, str):
                        if should_skip(node):
                            return {"__lang_item__": True, "slot": None, "original": node}
                        s = local_slot
                        local_slot += 1
                        unit_items.append((k_hint, node))
                        return {"__lang_item__": True, "slot": s, "original": node}
                    if isinstance(node, list):
                        return [map_q_json(v, k_hint) for v in node]
                    if isinstance(node, dict):
                        return {k: map_q_json(v, k) for k, v in node.items()}
                    return node

                targets_manifest.append(
                    {
                        "target_idx": target_idx,
                        "modpack_idx": mp_idx,
                        "modpack_name": mp["modpack_name"],
                        "kind": "quest",
                        "format": "json",
                        "source_path": str(src_path),
                        "output_path": str(tgt_path),
                        "structure": map_q_json(raw_json),
                    }
                )

            if unit_items:
                all_units.append(
                    {
                        "target_idx": target_idx,
                        "modpack_name": mp["modpack_name"],
                        "label": f"{mp['modpack_name']} / FTB Quests ({src_path.name})",
                        "kind": "quest",
                        "items": unit_items,
                    }
                )

        # 2) 외부(loose) lang 파일 (scope in ("loose", "resourcepack"))
        if scope in ("loose", "resourcepack"):
            for ll in mp.get("loose_langs", []):
                if ll.get("format") != "json":
                    continue
                src_path = mp_root / ll["source"]
                tgt_path = mp_root / ll["target"]
                if not src_path.exists():
                    continue
                en_data = parse_json_lenient(src_path.read_bytes())
                existing_data = parse_json_lenient(tgt_path.read_bytes()) if tgt_path.exists() else {}

                unit_items = []
                key_slots: list[dict[str, Any]] = []
                local_slot = 0
                for k, en_v in en_data.items():
                    if should_skip(en_v):
                        key_slots.append({"key": k, "slot": None, "value": en_v})
                    elif is_actually_translated(en_v, existing_data.get(k), locale):
                        key_slots.append({"key": k, "slot": None, "value": existing_data[k]})
                    else:
                        key_slots.append({"key": k, "slot": local_slot, "value": en_v})
                        unit_items.append((k, en_v))
                        local_slot += 1

                if not unit_items:
                    continue

                target_idx = len(targets_manifest)
                targets_manifest.append(
                    {
                        "target_idx": target_idx,
                        "modpack_idx": mp_idx,
                        "modpack_name": mp["modpack_name"],
                        "kind": "loose_lang",
                        "format": "json",
                        "source_path": str(src_path),
                        "output_path": str(tgt_path),
                        "key_slots": key_slots,
                    }
                )
                all_units.append(
                    {
                        "target_idx": target_idx,
                        "modpack_name": mp["modpack_name"],
                        "label": f"{mp['modpack_name']} / {ll['source']}",
                        "kind": "loose_lang",
                        "items": unit_items,
                    }
                )

        # 3) 모드 JAR 심층 번역 + 리소스팩 (scope == "resourcepack")
        if scope == "resourcepack":
            rp_dirname = _sanitize_pack_dirname(mp["modpack_name"], locale)
            rp_root = mp_root / "resourcepacks" / rp_dirname

            for mod in mp.get("mods", []):
                if mod["status"] not in ("TRANSLATE_FULL", "TRANSLATE_PARTIAL"):
                    continue
                modid = mod["modid"]
                if mod_filter and modid.lower() not in mod_filter:
                    continue

                jar_path = mp_root / "mods" / mod["jar"]
                if not jar_path.exists():
                    continue
                ext = mod.get("format", "json")
                en_internal = mod["en_internal_path"]
                loc_internal = mod.get("loc_internal_path")

                try:
                    with zipfile.ZipFile(jar_path, "r") as zf:
                        raw_en = zf.read(en_internal)
                        en_data = parse_json_lenient(raw_en) if ext == "json" else parse_legacy_lang(raw_en)
                        existing_data: dict[str, str] = {}
                        if loc_internal:
                            raw_loc = zf.read(loc_internal)
                            existing_data = (
                                parse_json_lenient(raw_loc) if ext == "json" else parse_legacy_lang(raw_loc)
                            )
                except Exception as exc:
                    print(f"[경고] JAR 읽기 실패 ({mod['jar']}): {exc}")
                    continue

                # 이미 리소스팩 패치 파일이 있으면 기존 번역도 재사용
                out_lang_path = rp_root / "assets" / modid / "lang" / f"{locale}.json"
                if out_lang_path.exists():
                    existing_data.update(parse_json_lenient(out_lang_path.read_bytes()))

                unit_items = []
                key_slots = []
                local_slot = 0
                for k, en_v in en_data.items():
                    if should_skip(en_v):
                        key_slots.append({"key": k, "slot": None, "value": en_v})
                    elif is_actually_translated(en_v, existing_data.get(k), locale):
                        key_slots.append({"key": k, "slot": None, "value": existing_data[k]})
                    else:
                        key_slots.append({"key": k, "slot": local_slot, "value": en_v})
                        unit_items.append((k, en_v))
                        local_slot += 1

                if not unit_items:
                    continue

                target_idx = len(targets_manifest)
                targets_manifest.append(
                    {
                        "target_idx": target_idx,
                        "modpack_idx": mp_idx,
                        "modpack_name": mp["modpack_name"],
                        "kind": "mod_jar",
                        "modid": modid,
                        "jar": mod["jar"],
                        "format": "json",
                        "output_path": str(out_lang_path),
                        "resourcepack_root": str(rp_root),
                        "pack_format": mp["pack_format"],
                        "supported_formats": mp["supported_formats"],
                        "key_slots": key_slots,
                    }
                )
                all_units.append(
                    {
                        "target_idx": target_idx,
                        "modpack_name": mp["modpack_name"],
                        "label": f"{mp['modpack_name']} / mod:{modid}",
                        "kind": "mod_jar",
                        "modid": modid,
                        "items": unit_items,
                    }
                )

    # 유닛들을 batch_size 기준으로 균등 분할 (큰 유닛은 여러 배치로 쪼개고, 작은 유닛들은 합침)
    batches_manifest: list[dict[str, Any]] = []
    current_lines: list[dict[str, Any]] = []
    current_labels: list[str] = []

    def flush_batch() -> None:
        nonlocal current_lines, current_labels
        if not current_lines:
            return
        batch_num = len(batches_manifest) + 1
        batch_id = f"batch_{batch_num:04d}"
        in_file = batches_dir / f"{batch_id}.txt"
        out_file = translated_dir / f"{batch_id}.txt"

        width = max(4, len(str(len(current_lines))))
        txt_lines = [
            f"[{idx:0{width}d}] {encode_line_text(entry['text'])}"
            for idx, entry in enumerate(current_lines, 1)
        ]
        in_file.write_text("\n".join(txt_lines) + "\n", encoding="utf-8")

        # 각 배치에 속한 키/모드 컨텍스트 요약 (워커 프롬프트용)
        batches_manifest.append(
            {
                "batch_id": batch_id,
                "input_txt": str(in_file),
                "translated_txt": str(out_file),
                "line_count": len(current_lines),
                "labels": sorted(set(current_labels)),
                "slots": [
                    {
                        "line_id": idx,
                        "target_idx": entry["target_idx"],
                        "slot": entry["slot"],
                        "key_hint": entry["key_hint"],
                    }
                    for idx, entry in enumerate(current_lines, 1)
                ],
            }
        )
        current_lines = []
        current_labels = []

    for unit in all_units:
        t_idx = unit["target_idx"]
        label = unit["label"]
        items = unit["items"]
        for slot_idx, (k_hint, text) in enumerate(items):
            current_lines.append(
                {"target_idx": t_idx, "slot": slot_idx, "key_hint": k_hint, "text": text}
            )
            current_labels.append(label)
            if len(current_lines) >= batch_size:
                flush_batch()
    flush_batch()

    manifest = {
        "locale": locale,
        "scope": scope,
        "batch_size": batch_size,
        "glossary_path": str(glossary_path),
        "modpacks": [
            {
                "modpack_idx": idx,
                "modpack_name": mp["modpack_name"],
                "root": mp["root"],
                "mc_version": mp["mc_version"],
                "pack_format": mp["pack_format"],
                "supported_formats": mp["supported_formats"],
                "resourcepack_root": str(
                    Path(mp["root"]) / "resourcepacks" / _sanitize_pack_dirname(mp["modpack_name"], locale)
                ),
            }
            for idx, mp in enumerate(report["modpacks"])
        ],
        "targets": targets_manifest,
        "batches": batches_manifest,
    }

    manifest_path = workdir / "batch_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    total_lines = sum(b["line_count"] for b in batches_manifest)
    print("[prepare-pack 완료]")
    print(f"  - 범위(scope): {scope}")
    print(f"  - 대상 타깃 수: {len(targets_manifest)}개 (퀘스트/외부언어/모드)")
    print(f"  - 총 번역 문자열: {total_lines}줄 -> {len(batches_manifest)}개 배치 ({batch_size}줄 단위)")
    print(f"  - 매니페스트: {manifest_path}")
    print(f"  - 용어집 시드: {glossary_path} ({len(merged_glossary)}개 용어)")


def run_build_pack(workdir: Path, create_zip: bool = False) -> None:
    """번역 완료된 모든 배치 텍스트를 병합하여 퀘스트/외부 lang/리소스팩 최종 생성."""
    manifest_path = workdir / "batch_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"매니페스트를 찾을 수 없습니다: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    locale: str = manifest["locale"]

    # target_idx -> {slot -> translated_str}
    resolved_by_target: dict[int, dict[int, str]] = {}
    missing_batches: list[str] = []

    for batch in manifest["batches"]:
        tr_path = Path(batch["translated_txt"])
        if not tr_path.exists():
            missing_batches.append(batch["batch_id"])
            continue
        tr_lines = load_translated_lines(tr_path)
        for slot_meta in batch["slots"]:
            lid = slot_meta["line_id"]
            if lid in tr_lines and tr_lines[lid] != "":
                resolved_by_target.setdefault(slot_meta["target_idx"], {})[slot_meta["slot"]] = tr_lines[lid]

    if missing_batches:
        print(f"[경고] 번역 파일이 없는 배치 ({len(missing_batches)}개): {', '.join(missing_batches[:10])}")

    created_rp_roots: dict[str, dict[str, Any]] = {}
    built_counts = {"quest": 0, "loose_lang": 0, "mod_jar": 0}
    total_translated = 0
    total_fallback = 0

    for target in manifest["targets"]:
        t_idx = target["target_idx"]
        slot_map = resolved_by_target.get(t_idx, {})
        kind = target["kind"]
        out_path = Path(target["output_path"])
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if kind == "quest" and target["format"] == "snbt":
            rebuilt_entries = []
            for entry in target["entries"]:
                if entry["type"] == "str":
                    it = entry["item"]
                    val = _pick_slot(it["slot"], it["original"], slot_map)
                    if it["slot"] is not None:
                        if it["slot"] in slot_map:
                            total_translated += 1
                        else:
                            total_fallback += 1
                    rebuilt_entries.append({"key": entry["key"], "type": "str", "value": val})
                else:
                    vals = []
                    for it in entry["items"]:
                        val = _pick_slot(it["slot"], it["original"], slot_map)
                        if it["slot"] is not None:
                            if it["slot"] in slot_map:
                                total_translated += 1
                            else:
                                total_fallback += 1
                        vals.append(val)
                    rebuilt_entries.append(
                        {
                            "key": entry["key"],
                            "type": "list",
                            "multiline": entry.get("multiline", False),
                            "values": vals,
                        }
                    )
            out_path.write_text(dump_snbt(rebuilt_entries), encoding="utf-8")
            built_counts["quest"] += 1

        elif kind == "quest" and target["format"] == "json":
            def rebuild_q_json(node: Any) -> Any:
                nonlocal total_translated, total_fallback
                if isinstance(node, dict):
                    if node.get("__lang_item__") is True:
                        s = node["slot"]
                        if s is not None:
                            if s in slot_map:
                                total_translated += 1
                            else:
                                total_fallback += 1
                        return _pick_slot(s, node["original"], slot_map)
                    return {k: rebuild_q_json(v) for k, v in node.items()}
                if isinstance(node, list):
                    return [rebuild_q_json(v) for v in node]
                return node

            out_path.write_text(
                json.dumps(rebuild_q_json(target["structure"]), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            built_counts["quest"] += 1

        else:
            # loose_lang 또는 mod_jar (둘 다 flat JSON)
            out_dict: dict[str, str] = {}
            for ks in target["key_slots"]:
                s = ks["slot"]
                orig = ks["value"]
                if s is None:
                    out_dict[ks["key"]] = orig
                elif s in slot_map:
                    out_dict[ks["key"]] = slot_map[s]
                    total_translated += 1
                else:
                    out_dict[ks["key"]] = orig
                    total_fallback += 1

            out_path.write_text(json.dumps(out_dict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            built_counts[kind] += 1

            if kind == "mod_jar":
                rp_root = target["resourcepack_root"]
                created_rp_roots[rp_root] = {
                    "modpack_name": target["modpack_name"],
                    "pack_format": target["pack_format"],
                    "supported_formats": target["supported_formats"],
                }

    # 리소스팩 pack.mcmeta 생성 및 선택적 .zip 패키징
    for rp_root_str, meta in created_rp_roots.items():
        rp_root = Path(rp_root_str)
        mcmeta = {
            "pack": {
                "pack_format": meta["pack_format"],
                "supported_formats": {
                    "min_inclusive": meta["supported_formats"][0],
                    "max_inclusive": meta["supported_formats"][1],
                },
                "description": f"{meta['modpack_name']} ({locale}) 자동 번역 패치",
            }
        }
        (rp_root / "pack.mcmeta").write_text(
            json.dumps(mcmeta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"  - 리소스팩 생성: {rp_root}")

        if create_zip:
            zip_path = rp_root.with_suffix(".zip")
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(rp_root.rglob("*")):
                    if f.is_file():
                        zf.write(f, f.relative_to(rp_root))
            print(f"  - 리소스팩 ZIP 생성: {zip_path}")

    print("[build-pack 완료]")
    print(f"  - 퀘스트 파일: {built_counts['quest']}개")
    print(f"  - 외부 언어 파일: {built_counts['loose_lang']}개")
    print(f"  - 리소스팩 모드 언어 파일: {built_counts['mod_jar']}개")
    print(f"  - 번역 적용: {total_translated}개, 미매칭 원문 유지: {total_fallback}개")


def _pick_slot(slot: int | None, original: str, slot_map: dict[int, str]) -> str:
    if slot is None:
        return original
    return slot_map.get(slot, original)


def run_validate_pack(workdir: Path) -> None:
    """생성된 모든 퀘스트/외부 lang/리소스팩 JSON·SNBT·pack.mcmeta 일괄 검증."""
    manifest_path = workdir / "batch_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"매니페스트를 찾을 수 없습니다: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    all_errors: list[str] = []
    all_warnings: list[str] = []

    # 1) 모든 배치 텍스트 검증
    for batch in manifest["batches"]:
        in_p = Path(batch["input_txt"])
        tr_p = Path(batch["translated_txt"])
        if not tr_p.exists():
            all_errors.append(f"번역 배치 누락: {tr_p}")
            continue
        in_lines = in_p.read_text(encoding="utf-8-sig").splitlines()
        tr_lines = tr_p.read_text(encoding="utf-8-sig").splitlines()
        if len(in_lines) != len(tr_lines):
            all_errors.append(
                f"{batch['batch_id']} 줄 수 불일치: 원문={len(in_lines)}, 번역={len(tr_lines)}"
            )
        tr_map = load_translated_lines(tr_p)
        for raw in in_lines:
            m = _TRANSLATED_LINE_RE.match(raw)
            if not m:
                continue
            lid = int(m.group(1))
            orig_val = m.group(2)
            if lid not in tr_map:
                all_errors.append(f"{batch['batch_id']} 번호 누락: [{lid:04d}]")
            else:
                if not _check_placeholders(orig_val, tr_map[lid]):
                    all_warnings.append(f"{batch['batch_id']} [{lid:04d}] 플레이스홀더 불일치 가능")

    # 2) 모든 출력 파일 문법 검증
    checked_rps: set[str] = set()
    for target in manifest["targets"]:
        out_path = Path(target["output_path"])
        kind = target["kind"]
        if kind == "quest":
            errs, warns = validate_single_pair(Path(target["source_path"]), out_path)
            all_errors.extend(f"[{out_path.name}] {e}" for e in errs)
            all_warnings.extend(f"[{out_path.name}] {w}" for w in warns)
        else:
            if not out_path.exists():
                all_errors.append(f"출력 파일 누락: {out_path}")
                continue
            try:
                data = json.loads(out_path.read_text(encoding="utf-8-sig"))
                if not isinstance(data, dict):
                    all_errors.append(f"JSON 객체 아님: {out_path}")
                elif len(data) != len(target["key_slots"]):
                    all_errors.append(
                        f"키 개수 불일치 ({out_path.name}): 예상={len(target['key_slots'])}, 실제={len(data)}"
                    )
            except Exception as exc:
                all_errors.append(f"JSON 문법 오류 ({out_path}): {exc}")

            if kind == "mod_jar":
                rp_root = target["resourcepack_root"]
                if rp_root not in checked_rps:
                    checked_rps.add(rp_root)
                    mcmeta_path = Path(rp_root) / "pack.mcmeta"
                    if not mcmeta_path.exists():
                        all_errors.append(f"pack.mcmeta 누락: {mcmeta_path}")
                    else:
                        try:
                            mc = json.loads(mcmeta_path.read_text(encoding="utf-8-sig"))
                            if "pack" not in mc or "pack_format" not in mc["pack"]:
                                all_errors.append(f"pack.mcmeta 필드 오류: {mcmeta_path}")
                        except Exception as exc:
                            all_errors.append(f"pack.mcmeta JSON 오류: {exc}")

    if all_warnings:
        print(f"[경고 {len(all_warnings)}건]")
        for w in all_warnings[:15]:
            print(f"  - {w}")

    if all_errors:
        print(f"[validate-pack 실패: 오류 {len(all_errors)}건]", file=sys.stderr)
        for e in all_errors[:25]:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)

    print(
        f"[validate-pack 통과] 배치 {len(manifest['batches'])}개, "
        f"타깃 파일 {len(manifest['targets'])}개, 리소스팩 {len(checked_rps)}개 — 문법·구조 오류 0건!"
    )


# ---------------------------------------------------------------------------
# CLI 진입점
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="마인크래프트 모드팩 & FTB Quests 언어 파일 추출·병합·리소스팩 빌드·검증 도구"
    )
    subparsers = parser.add_subparsers(dest="mode", required=True)

    # 단일 파일 모드
    p_extract = subparsers.add_parser("extract", help="단일 파일에서 번역할 문자열 추출")
    p_extract.add_argument("-i", "--input", type=Path, default=None)
    p_extract.add_argument("-m", "--map", type=Path, default=Path("keys_map.json"))
    p_extract.add_argument("-o", "--out", type=Path, default=Path("to_translate.txt"))
    p_extract.add_argument("-e", "--existing", type=Path, default=None, help="기존 번역 JSON(증분 추출용)")
    p_extract.add_argument("-l", "--locale", type=str, default="ko_kr")

    p_merge = subparsers.add_parser("merge", help="단일 파일 번역문 병합")
    p_merge.add_argument("-t", "--translated", type=Path, default=Path("translated.txt"))
    p_merge.add_argument("-m", "--map", type=Path, default=Path("keys_map.json"))
    p_merge.add_argument("-l", "--locale", type=str, default="ko_kr")
    p_merge.add_argument("-o", "--out", type=Path, default=None)

    p_val = subparsers.add_parser("validate", help="단일 파일 문법·구조 검증")
    p_val.add_argument("-i", "--input", type=Path, default=None)
    p_val.add_argument("-o", "--out", type=Path, default=None)
    p_val.add_argument("-l", "--locale", type=str, default="ko_kr")
    p_val.add_argument("--to-translate", type=Path, default=Path("to_translate.txt"))
    p_val.add_argument("-t", "--translated", type=Path, default=Path("translated.txt"))

    # 모드팩 / 다중 모드팩 배치 모드
    p_prep = subparsers.add_parser("prepare-pack", help="스캔 리포트 기반 모드팩 번역 배치 생성")
    p_prep.add_argument("--report", type=Path, default=Path("_mc_translate_tmp/scan_report.json"))
    p_prep.add_argument(
        "--scope",
        choices=["quests", "loose", "resourcepack"],
        required=True,
        help="quests(퀘스트만), loose(퀘스트+외부 lang), resourcepack(퀘스트+외부+모드 JAR 리소스팩)",
    )
    p_prep.add_argument("--workdir", type=Path, default=Path("_mc_translate_tmp"))
    p_prep.add_argument("--batch-size", type=int, default=250, help="배치당 최대 번역 줄 수 (기본값: 250)")
    p_prep.add_argument(
        "--mods",
        type=str,
        default=None,
        help="특정 modid만 선택 번역 (쉼표 구분, 예: create_new_age,create_optical)",
    )

    p_build = subparsers.add_parser("build-pack", help="번역 배치 병합 및 리소스팩 생성")
    p_build.add_argument("--workdir", type=Path, default=Path("_mc_translate_tmp"))
    p_build.add_argument("--zip", action="store_true", help="리소스팩 .zip 압축본도 함께 생성")

    p_vpack = subparsers.add_parser("validate-pack", help="모드팩 전체 생성물 일괄 검증")
    p_vpack.add_argument("--workdir", type=Path, default=Path("_mc_translate_tmp"))

    args = parser.parse_args()

    try:
        if args.mode == "extract":
            input_path = args.input if args.input is not None else resolve_default_input()
            run_extract(input_path, args.map, args.out, existing_path=args.existing, locale=args.locale)
        elif args.mode == "merge":
            run_merge(args.translated, args.map, args.out, locale=args.locale)
        elif args.mode == "validate":
            input_path = args.input if args.input is not None else resolve_default_input()
            ext = input_path.suffix.lower()
            out_path = args.out if args.out is not None else Path(f"{args.locale}{ext}")
            errs, warns = validate_single_pair(input_path, out_path, args.to_translate, args.translated)
            if warns:
                print(f"[경고 {len(warns)}건]")
                for w in warns[:10]:
                    print(f"  - {w}")
            if errs:
                print(f"[검증 실패: 오류 {len(errs)}건]", file=sys.stderr)
                for e in errs[:20]:
                    print(f"  - {e}", file=sys.stderr)
                sys.exit(1)
            print(f"[validate 통과] {out_path} — 문법 및 구조 오류 0건!")
        elif args.mode == "prepare-pack":
            mod_filter = (
                {m.strip().lower() for m in args.mods.split(",") if m.strip()}
                if args.mods
                else None
            )
            run_prepare_pack(args.report, args.scope, args.workdir, args.batch_size, mod_filter=mod_filter)
        elif args.mode == "build-pack":
            run_build_pack(args.workdir, create_zip=args.zip)
        elif args.mode == "validate-pack":
            run_validate_pack(args.workdir)
    except Exception as exc:
        print(f"[오류] {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
