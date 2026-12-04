#!/usr/bin/env python3
"""
마인크래프트 모드팩 최상위 폴더 심층 스캐너 (다중 모드팩 지원).

기능:
  1. 모드팩 최상위 폴더에서 FTB Quests, 외부(loose) lang 파일, mods/*.jar 전체 탐색
  2. Minecraft 버전 및 리소스팩 pack_format 자동 감지
  3. 수백 개 모드 중 번역이 불필요한 모드(라이브러리/성능/언어파일 없음/기술·설정 전용/이미 번역됨) 자동 필터링
  4. 영문 복붙 더미 ko_kr.json을 실제 번역으로 오인하지 않도록 실번역률(coverage) 계산
  5. 이미 번역된 핵심 모드에서 아이템·블록 용어집 시드(glossary_seed) 자동 추출
  6. 여러 모드팩을 동시에 입력받아 통합 스캔 리포트 생성

사용법:
  python scan_modpack.py <modpack_root> [modpack_root2 ...]
                         [--locale ko_kr]
                         [--coverage-threshold 0.90]
                         [--include-config-mods]
                         [--out scan_report.json]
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
# Minecraft 버전 -> 리소스팩 pack_format 매핑
# ---------------------------------------------------------------------------

_MC_PACK_FORMAT_TABLE: list[tuple[tuple[int, int, int], int]] = [
    ((1, 21, 5), 55),
    ((1, 21, 4), 46),
    ((1, 21, 2), 42),
    ((1, 21, 0), 34),
    ((1, 20, 5), 32),
    ((1, 20, 3), 22),
    ((1, 20, 2), 18),
    ((1, 20, 0), 15),
    ((1, 19, 4), 13),
    ((1, 19, 3), 12),
    ((1, 19, 0), 9),
    ((1, 18, 0), 8),
    ((1, 17, 0), 7),
    ((1, 16, 2), 6),
    ((1, 15, 0), 5),
    ((1, 13, 0), 4),
    ((1, 11, 0), 3),
    ((1, 9, 0), 2),
    ((1, 6, 1), 1),
]

# 순수 라이브러리 / 성능 / 셰이더 / 인프라 네임스페이스 (번역 불필요)
KNOWN_SKIP_NAMESPACES: set[str] = {
    "minecraft",
    "realms",
    "forge",
    "neoforge",
    "fml",
    "fabric",
    "fabric-api",
    "fabricloader",
    "c",
    "common",
    "architectury",
    "cloth-config",
    "cloth-config2",
    "kotlinforforge",
    "fabric-language-kotlin",
    "sodium",
    "embeddium",
    "rubidium",
    "iris",
    "oculus",
    "ferritecore",
    "modernfix",
    "immediatelyfast",
    "entityculling",
    "krypton",
    "lithium",
    "starlight",
    "canary",
    "radium",
    "spark",
    "mixinextras",
    "moonlight",
    "balm",
    "bookshelf",
    "placebo",
    "puzzleslib",
    "collective",
    "yungsapi",
    "polylib",
    "supermartijn642corelib",
    "supermartijn642configlib",
    "resourcefullib",
    "resourcefulconfig",
    "fzzy_config",
    "configured",
    "catalogue",
    "modmenu",
    "yet_another_config_lib_v3",
    "yacl",
    "owo",
    "cardinal-components",
    "cardinal-components-base",
    "citadel",
    "geckolib",
    "geckolib3",
    "azurelib",
    "flib",
    "valhelsia_core",
    "iceberg",
    "prism",
    "patchouli",  # 책 본문은 별도 처리, 코어 UI는 대부분 번역됨
    "badoptimizations",
    "noisium",
    "clumps",
    "fastload",
    "fastsuite",
    "fastfurnace",
    "fastworkbench",
    "aiimprovements",
    "smoothboot",
    "memoryleakfix",
    "lazydfu",
    "letmedespawn",
    "alternate-current",
    "ksyxis",
    "connectivity",
    "packetfixer",
    "redirector",
    "searchables",
    "controlling",
    "appleskin",
    "mousetweaks",
    "shutupexperimentalsettings",
    "defaultoptions",
    "crashutilities",
    "notenoughcrashes",
    "reauth",
}

# 게임플레이 콘텐츠 키 접두사 / 패턴
_GAMEPLAY_PREFIXES = (
    "item.",
    "block.",
    "entity.",
    "fluid.",
    "fluid_type.",
    "effect.",
    "enchantment.",
    "biome.",
    "advancement.",
    "advancements.",
    "tooltip.",
    "itemGroup.",
    "itemgroup.",
    "creativetab.",
    "creative_tab.",
    "tab.",
    "jei.",
    "emi.",
    "ponder.",
    "jade.",
    "waila.",
    "curios.",
    "trinkets.",
    "stat.",
    "death.",
    "subtitles.",
    "quest.",
    "book.",
    "gui.",
    "container.",
    "screen.",
    "message.",
    "chat.",
    "ability.",
    "skill.",
    "spell.",
    "trait.",
    "modifier.",
    "material.",
    "recipe.",
    "tag.item.",
    "tag.block.",
    "tag.fluid.",
    "structure.",
    "dimension.",
    "upgrade.",
    "trim_material.",
    "trim_pattern.",
    "painting.",
    "jukebox_song.",
)

_TECHNICAL_PATTERNS = (
    ".configuration.",
    ".config.",
    "text.autoconfig.",
    "yacl.",
    "key.",
    "options.",
    "commands.",
    "command.",
    "argument.",
    "debug.",
    "fml.",
    "pack.",
    "modmenu.",
    "gamerule.",
    "subtitle.",
)

_NUMBER_ONLY_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)*$")
_CONTROL_TAG_ONLY_RE = re.compile(r"^\{[^{}]+\}$")
_HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3131-\u318e]")
_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def should_skip_value(text: str) -> bool:
    """번역 불필요한 단일 문자열 판별."""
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


def parse_json_lenient(raw_bytes: bytes) -> dict[str, str]:
    """UTF-8(BOM 포함) 및 일부 모드의 느슨한 JSON(끝 쉼표/주석)을 안전하게 파싱."""
    text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # 끝 쉼표 제거 후 재시도
        cleaned = re.sub(r",(\s*[}\]])", r"\1", text)
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            return {}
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


def is_actually_translated(en_val: str, loc_val: str | None, locale: str) -> bool:
    """단순 영문 복붙이 아닌 실제 번역인지 판별."""
    if not loc_val or not isinstance(loc_val, str):
        return False
    loc_s = loc_val.strip()
    en_s = en_val.strip()
    if not loc_s:
        return False
    if locale.startswith("ko") and _HANGUL_RE.search(loc_s):
        return True
    if loc_s != en_s:
        # 비영어 로케일의 경우 한글/비ASCII 포함 또는 원문과 다르면 번역된 것으로 인정
        if not locale.startswith("en"):
            return True
    # 영문과 완전히 같으면 미번역으로 간주 (단, 고유명사/기호만 있는 짧은 문자열 제외)
    if not re.search(r"[A-Za-z]{3,}", en_s):
        return True
    return False


def classify_key(key: str) -> str:
    """언어 키를 게임플레이 카테고리로 분류."""
    kl = key.lower()
    if kl.startswith("item."):
        return "items"
    if kl.startswith("block."):
        return "blocks"
    if kl.startswith("entity."):
        return "entities"
    if kl.startswith(("advancement.", "advancements.")):
        return "advancements"
    if "ponder" in kl:
        return "ponder"
    if "tooltip" in kl or ".desc" in kl or ".description" in kl:
        return "tooltips"
    if kl.startswith(("gui.", "container.", "screen.", "itemgroup.", "creativetab.", "tab.")):
        return "gui"
    if kl.startswith(("effect.", "enchantment.", "biome.", "fluid.", "fluid_type.", "jei.", "emi.")):
        return "gameplay_other"
    if any(p in kl for p in _TECHNICAL_PATTERNS) or kl.startswith(("key.", "options.", "commands.", "text.autoconfig.")):
        return "technical"
    if kl.startswith(_GAMEPLAY_PREFIXES):
        return "gameplay_other"
    return "other"


def mc_version_to_pack_format(version_str: str | None) -> tuple[int, list[int]]:
    """Minecraft 버전 문자열을 pack_format과 supported_formats 범위로 변환."""
    if not version_str:
        return 15, [15, 46]
    m = _SEMVER_RE.search(version_str)
    if not m:
        return 15, [15, 46]
    ver = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    for threshold, fmt in _MC_PACK_FORMAT_TABLE:
        if ver >= threshold:
            return fmt, [min(fmt, 15), max(fmt, 46)]
    return 15, [15, 46]


def detect_mc_version(root: Path) -> str | None:
    """모드팩 최상위 폴더의 런처 메타데이터에서 Minecraft 버전 감지."""
    # 1. CurseForge: minecraftinstance.json
    cf = root / "minecraftinstance.json"
    if cf.exists():
        try:
            data = json.loads(cf.read_text(encoding="utf-8-sig", errors="replace"))
            ver = (
                data.get("gameVersion")
                or data.get("baseModLoader", {}).get("minecraftVersion")
            )
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        except Exception:
            pass

    # 2. Prism / MultiMC: mmc-pack.json (루트 또는 상위 폴더)
    for candidate in (root / "mmc-pack.json", root.parent / "mmc-pack.json"):
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8-sig", errors="replace"))
                for comp in data.get("components", []):
                    if comp.get("uid") == "net.minecraft" and comp.get("version"):
                        return str(comp["version"])
            except Exception:
                pass

    # 3. Modrinth: profile.json
    mr = root / "profile.json"
    if mr.exists():
        try:
            data = json.loads(mr.read_text(encoding="utf-8-sig", errors="replace"))
            ver = data.get("game_version") or data.get("metadata", {}).get("game_version")
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        except Exception:
            pass

    # 4. logs/latest.log 또는 mods 파일명에서 추정
    latest_log = root / "logs" / "latest.log"
    if latest_log.exists():
        try:
            head = latest_log.read_text(encoding="utf-8", errors="replace")[:8000]
            m = re.search(r"Minecraft\s+(1\.\d+(?:\.\d+)?)", head)
            if m:
                return m.group(1)
        except Exception:
            pass

    return None


def collect_existing_resourcepack_langs(root: Path, locale: str) -> dict[str, dict[str, str]]:
    """이미 설치된 리소스팩(폴더 및 .zip)에 들어있는 <locale>.json 수집."""
    existing: dict[str, dict[str, str]] = {}
    rp_dir = root / "resourcepacks"
    if not rp_dir.exists():
        return existing

    lang_suffix = f"/lang/{locale}.json"

    for entry in sorted(rp_dir.iterdir()):
        # 우리가 생성할 패치 폴더 자체는 중복 카운트 방지(선택적)
        if entry.is_dir():
            assets_dir = entry / "assets"
            if not assets_dir.exists():
                continue
            for mod_dir in assets_dir.iterdir():
                if not mod_dir.is_dir():
                    continue
                lf = mod_dir / "lang" / f"{locale}.json"
                if lf.exists():
                    parsed = parse_json_lenient(lf.read_bytes())
                    if parsed:
                        existing.setdefault(mod_dir.name, {}).update(parsed)
        elif entry.is_file() and entry.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(entry, "r") as zf:
                    for name in zf.namelist():
                        low = name.lower()
                        if low.startswith("assets/") and low.endswith(lang_suffix):
                            parts = name.split("/")
                            if len(parts) >= 4:
                                modid = parts[1]
                                parsed = parse_json_lenient(zf.read(name))
                                if parsed:
                                    existing.setdefault(modid, {}).update(parsed)
            except Exception:
                continue

    return existing


def scan_quests(root: Path, locale: str) -> list[dict[str, Any]]:
    """FTB Quests 및 기타 퀘스트 언어 파일 탐색."""
    results: list[dict[str, Any]] = []
    candidates = [
        root / "config" / "ftbquests" / "quests" / "lang" / "en_us.snbt",
        root / "config" / "ftbquests" / "quests" / "lang" / "en_us.json",
    ]
    # 하위 폴더에 다른 ftbquests 경로가 있을 수도 있으므로 보조 탐색
    ftb_base = root / "config" / "ftbquests"
    if ftb_base.exists():
        for p in ftb_base.rglob("en_us.snbt"):
            if p not in candidates:
                candidates.append(p)
        for p in ftb_base.rglob("en_us.json"):
            if p not in candidates:
                candidates.append(p)

    seen: set[Path] = set()
    for p in candidates:
        if not p.exists() or p in seen:
            continue
        seen.add(p)
        target = p.with_name(f"{locale}{p.suffix}")
        results.append(
            {
                "kind": "ftbquests",
                "source": str(p.relative_to(root)).replace("\\", "/"),
                "target": str(target.relative_to(root)).replace("\\", "/"),
                "format": p.suffix.lower().lstrip("."),
                "target_exists": target.exists(),
                "size_bytes": p.stat().st_size,
            }
        )
    return results


def scan_loose_lang_files(root: Path, locale: str) -> list[dict[str, Any]]:
    """config, kubejs, openloader, global_packs 등 외부 언어 파일 탐색."""
    search_roots = [
        root / "kubejs" / "assets",
        root / "openloader",
        root / "global_packs",
        root / "config",
    ]
    results: list[dict[str, Any]] = []
    seen: set[Path] = set()

    for base in search_roots:
        if not base.exists():
            continue
        for ext in ("en_us.json", "en_us.snbt"):
            for p in base.rglob(ext):
                if p in seen:
                    continue
                # ftbquests는 quest 섹션에서 별도 관리
                rel_str = str(p.relative_to(root)).replace("\\", "/")
                if "config/ftbquests/" in rel_str.lower():
                    continue
                seen.add(p)

                target = p.with_name(f"{locale}{p.suffix}")
                en_count = 0
                missing_count = 0
                coverage = 0.0
                if p.suffix.lower() == ".json":
                    en_data = parse_json_lenient(p.read_bytes())
                    en_trans = {k: v for k, v in en_data.items() if not should_skip_value(v)}
                    en_count = len(en_trans)
                    loc_data = parse_json_lenient(target.read_bytes()) if target.exists() else {}
                    translated = sum(
                        1 for k, v in en_trans.items() if is_actually_translated(v, loc_data.get(k), locale)
                    )
                    missing_count = en_count - translated
                    coverage = round(translated / en_count, 4) if en_count else 1.0

                results.append(
                    {
                        "kind": "loose_lang",
                        "source": rel_str,
                        "target": str(target.relative_to(root)).replace("\\", "/"),
                        "format": p.suffix.lower().lstrip("."),
                        "target_exists": target.exists(),
                        "translatable_keys": en_count,
                        "missing_keys": missing_count,
                        "coverage": coverage,
                    }
                )
    return results


def scan_mod_jars(
    root: Path,
    locale: str,
    coverage_threshold: float,
    include_config_mods: bool,
    existing_rp_langs: dict[str, dict[str, str]],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """mods/*.jar 전체를 심층 스캔하고 번역 불필요 모드를 필터링."""
    mods_dir = root / "mods"
    if not mods_dir.exists():
        return [], {}

    jar_files = sorted(mods_dir.glob("*.jar"))
    mod_records: list[dict[str, Any]] = []
    glossary_seed: dict[str, str] = {}

    en_json_re = re.compile(r"^assets/([^/]+)/lang/en_us\.json$", re.IGNORECASE)
    en_lang_re = re.compile(r"^assets/([^/]+)/lang/en_us\.lang$", re.IGNORECASE)

    for jar_path in jar_files:
        jar_name = jar_path.name
        try:
            with zipfile.ZipFile(jar_path, "r") as zf:
                names = zf.namelist()
                name_lookup = {n.lower(): n for n in names}

                en_entries: list[tuple[str, str, str]] = []  # (modid, internal_path, ext)
                for n in names:
                    m = en_json_re.match(n)
                    if m:
                        en_entries.append((m.group(1), n, "json"))
                        continue
                    m2 = en_lang_re.match(n)
                    if m2:
                        en_entries.append((m2.group(1), n, "lang"))

                if not en_entries:
                    mod_records.append(
                        {
                            "jar": jar_name,
                            "modid": None,
                            "status": "SKIP_NO_LANG",
                            "reason": "en_us 언어 파일 없음 (라이브러리/코어 모드)",
                        }
                    )
                    continue

                for modid, en_internal, ext in en_entries:
                    if modid.lower() in KNOWN_SKIP_NAMESPACES:
                        # 이미 번역된 용어집 시드만 수집하고 스킵
                        loc_internal = name_lookup.get(f"assets/{modid.lower()}/lang/{locale.lower()}.{ext}")
                        if loc_internal:
                            _collect_glossary_from_jar(zf, en_internal, loc_internal, ext, locale, glossary_seed)
                        mod_records.append(
                            {
                                "jar": jar_name,
                                "modid": modid,
                                "status": "SKIP_KNOWN_LIBRARY",
                                "reason": "알려진 라이브러리/성능/인프라 네임스페이스",
                            }
                        )
                        continue

                    raw_en = zf.read(en_internal)
                    en_data = parse_json_lenient(raw_en) if ext == "json" else parse_legacy_lang(raw_en)
                    en_trans = {k: v for k, v in en_data.items() if not should_skip_value(v)}

                    if not en_trans:
                        mod_records.append(
                            {
                                "jar": jar_name,
                                "modid": modid,
                                "status": "SKIP_NO_LANG",
                                "reason": "번역 가능한 유효 문자열 0개",
                            }
                        )
                        continue

                    # JAR 내부 + 기존 리소스팩의 <locale> 번역 합산
                    loc_data: dict[str, str] = {}
                    loc_internal = name_lookup.get(f"assets/{modid.lower()}/lang/{locale.lower()}.{ext}")
                    if loc_internal:
                        raw_loc = zf.read(loc_internal)
                        loc_data.update(
                            parse_json_lenient(raw_loc) if ext == "json" else parse_legacy_lang(raw_loc)
                        )
                    if modid in existing_rp_langs:
                        loc_data.update(existing_rp_langs[modid])

                    # 용어집 시드 수집 (item.*, block.*, entity.* 중 실제 번역된 항목)
                    for k, en_v in en_trans.items():
                        if k.startswith(("item.", "block.", "entity.")) and is_actually_translated(
                            en_v, loc_data.get(k), locale
                        ):
                            en_clean = en_v.strip()
                            loc_clean = loc_data[k].strip()
                            if 2 <= len(en_clean) <= 45 and en_clean not in glossary_seed:
                                glossary_seed[en_clean] = loc_clean

                    # 카테고리 분석 및 실번역률 계산
                    categories: dict[str, int] = {}
                    translated_count = 0
                    missing_keys: list[str] = []
                    sample_items: list[str] = []

                    for k, en_v in en_trans.items():
                        cat = classify_key(k)
                        categories[cat] = categories.get(cat, 0) + 1
                        if is_actually_translated(en_v, loc_data.get(k), locale):
                            translated_count += 1
                        else:
                            missing_keys.append(k)
                            if cat in ("items", "blocks") and len(sample_items) < 8:
                                sample_items.append(en_v)

                    total_keys = len(en_trans)
                    coverage = round(translated_count / total_keys, 4) if total_keys else 1.0
                    gameplay_keys = sum(
                        cnt for cat, cnt in categories.items() if cat != "technical"
                    )
                    tech_ratio = categories.get("technical", 0) / total_keys if total_keys else 0.0

                    # 필터링 판정
                    if coverage >= coverage_threshold:
                        status = "SKIP_ALREADY_LOCALIZED"
                        reason = f"이미 번역됨 ({coverage * 100:.1f}% >= {coverage_threshold * 100:.0f}%)"
                    elif not include_config_mods and gameplay_keys == 0 and (tech_ratio >= 0.85 or total_keys < 30):
                        status = "SKIP_TECHNICAL_ONLY"
                        reason = f"설정/키바인드 전용 (게임플레이 키 0개, 총 {total_keys}개)"
                    elif translated_count > 0:
                        status = "TRANSLATE_PARTIAL"
                        reason = f"부분 번역 ({coverage * 100:.1f}%) — 미번역 {len(missing_keys)}개만 증분 번역"
                    else:
                        status = "TRANSLATE_FULL"
                        reason = f"미번역 — 총 {len(missing_keys)}개 번역 필요"

                    mod_records.append(
                        {
                            "jar": jar_name,
                            "modid": modid,
                            "format": ext,
                            "en_internal_path": en_internal,
                            "loc_internal_path": loc_internal,
                            "status": status,
                            "reason": reason,
                            "total_keys": total_keys,
                            "translated_keys": translated_count,
                            "missing_keys": len(missing_keys),
                            "coverage": coverage,
                            "categories": categories,
                            "sample_items": sample_items,
                        }
                    )
        except zipfile.BadZipFile:
            mod_records.append(
                {
                    "jar": jar_name,
                    "modid": None,
                    "status": "SKIP_ERROR",
                    "reason": "손상되었거나 읽을 수 없는 JAR 파일",
                }
            )
        except Exception as exc:
            mod_records.append(
                {
                    "jar": jar_name,
                    "modid": None,
                    "status": "SKIP_ERROR",
                    "reason": f"스캔 오류: {exc}",
                }
            )

    return mod_records, glossary_seed


def _collect_glossary_from_jar(
    zf: zipfile.ZipFile,
    en_internal: str,
    loc_internal: str,
    ext: str,
    locale: str,
    glossary_seed: dict[str, str],
) -> None:
    try:
        en_data = parse_json_lenient(zf.read(en_internal)) if ext == "json" else parse_legacy_lang(zf.read(en_internal))
        loc_data = parse_json_lenient(zf.read(loc_internal)) if ext == "json" else parse_legacy_lang(zf.read(loc_internal))
        for k, en_v in en_data.items():
            if k.startswith(("item.", "block.", "entity.")) and not should_skip_value(en_v):
                if is_actually_translated(en_v, loc_data.get(k), locale):
                    en_clean = en_v.strip()
                    loc_clean = loc_data[k].strip()
                    if 2 <= len(en_clean) <= 45 and en_clean not in glossary_seed:
                        glossary_seed[en_clean] = loc_clean
    except Exception:
        pass


def scan_single_modpack(
    root: Path,
    locale: str,
    coverage_threshold: float,
    include_config_mods: bool,
) -> dict[str, Any]:
    root = root.resolve()
    mc_ver = detect_mc_version(root)
    pack_format, supported_formats = mc_version_to_pack_format(mc_ver)
    existing_rp_langs = collect_existing_resourcepack_langs(root, locale)

    quests = scan_quests(root, locale)
    loose_langs = scan_loose_lang_files(root, locale)
    mods, glossary_seed = scan_mod_jars(
        root,
        locale=locale,
        coverage_threshold=coverage_threshold,
        include_config_mods=include_config_mods,
        existing_rp_langs=existing_rp_langs,
    )

    counts_by_status: dict[str, int] = {}
    total_missing_mod_keys = 0
    for m in mods:
        st = m["status"]
        counts_by_status[st] = counts_by_status.get(st, 0) + 1
        if st in ("TRANSLATE_FULL", "TRANSLATE_PARTIAL"):
            total_missing_mod_keys += m.get("missing_keys", 0)

    return {
        "modpack_name": root.name,
        "root": str(root),
        "locale": locale,
        "mc_version": mc_ver or "unknown",
        "pack_format": pack_format,
        "supported_formats": supported_formats,
        "summary": {
            "quest_files": len(quests),
            "loose_lang_files": len(loose_langs),
            "total_jar_entries": len(mods),
            "mods_need_translation": counts_by_status.get("TRANSLATE_FULL", 0)
            + counts_by_status.get("TRANSLATE_PARTIAL", 0),
            "mods_full_translate": counts_by_status.get("TRANSLATE_FULL", 0),
            "mods_partial_translate": counts_by_status.get("TRANSLATE_PARTIAL", 0),
            "mods_skipped_already_localized": counts_by_status.get("SKIP_ALREADY_LOCALIZED", 0),
            "mods_skipped_library_or_nolang": counts_by_status.get("SKIP_NO_LANG", 0)
            + counts_by_status.get("SKIP_KNOWN_LIBRARY", 0),
            "mods_skipped_technical": counts_by_status.get("SKIP_TECHNICAL_ONLY", 0),
            "total_missing_mod_keys": total_missing_mod_keys,
            "glossary_seed_terms": len(glossary_seed),
        },
        "quests": quests,
        "loose_langs": loose_langs,
        "mods": mods,
        "glossary_seed": glossary_seed,
    }


def print_summary(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"모드팩 스캔 결과: 총 {len(report['modpacks'])}개 모드팩 (대상 로케일: {report['locale']})")
    print("=" * 72)
    for mp in report["modpacks"]:
        s = mp["summary"]
        print(f"\n[{mp['modpack_name']}] ({mp['root']})")
        print(f"  - Minecraft 버전: {mp['mc_version']} (pack_format: {mp['pack_format']})")
        print(f"  - [모드 1] 퀘스트 언어 파일: {s['quest_files']}개")
        for q in mp["quests"]:
            mark = "기존 번역 있음" if q["target_exists"] else "미번역"
            print(f"      * {q['source']} ({mark})")
        print(f"  - [모드 2] 외부(loose) 언어 파일: {s['loose_lang_files']}개")
        print(f"  - [모드 3] JAR 모드 분석: 총 {s['total_jar_entries']}개 항목")
        print(f"      * 번역 필요: {s['mods_need_translation']}개 (전체 {s['mods_full_translate']} / 증분 {s['mods_partial_translate']}) — 총 {s['total_missing_mod_keys']}개 키")
        print(f"      * 자동 제외 — 이미 번역됨: {s['mods_skipped_already_localized']}개")
        print(f"      * 자동 제외 — 라이브러리/언어파일 없음: {s['mods_skipped_library_or_nolang']}개")
        print(f"      * 자동 제외 — 설정·기술 키 전용: {s['mods_skipped_technical']}개")
        print(f"  - 자동 추출 용어집 시드: {s['glossary_seed_terms']}개 용어")

        top_mods = sorted(
            [m for m in mp["mods"] if m["status"] in ("TRANSLATE_FULL", "TRANSLATE_PARTIAL")],
            key=lambda x: x.get("missing_keys", 0),
            reverse=True,
        )[:10]
        if top_mods:
            print("  - 번역 필요 상위 모드 (최대 10개):")
            for m in top_mods:
                tag = "증분" if m["status"] == "TRANSLATE_PARTIAL" else "전체"
                print(
                    f"      * {m['modid']} [{tag}] {m['missing_keys']}키 "
                    f"(기존 {m['coverage'] * 100:.0f}%) — {m['jar']}"
                )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="마인크래프트 모드팩 최상위 폴더 스캐너 (퀘스트 / 외부 lang / 모드 JAR 심층 분석)"
    )
    parser.add_argument(
        "roots",
        nargs="*",
        type=Path,
        default=[Path(".")],
        help="스캔할 모드팩 최상위 폴더 경로 (여러 개 지정 가능, 기본값: 현재 폴더)",
    )
    parser.add_argument(
        "-l", "--locale", type=str, default="ko_kr",
        help="대상 언어 로케일 (기본값: ko_kr)",
    )
    parser.add_argument(
        "--coverage-threshold", type=float, default=0.90,
        help="이 비율 이상 번역된 모드는 자동 제외 (기본값: 0.90)",
    )
    parser.add_argument(
        "--include-config-mods", action="store_true",
        help="설정/키바인드 전용 모드도 번역 대상에 포함",
    )
    parser.add_argument(
        "-o", "--out", type=Path, default=Path("_mc_translate_tmp/scan_report.json"),
        help="스캔 리포트 JSON 저장 경로 (기본값: _mc_translate_tmp/scan_report.json)",
    )

    args = parser.parse_args()
    roots = args.roots or [Path(".")]

    modpacks: list[dict[str, Any]] = []
    for r in roots:
        if not r.exists() or not r.is_dir():
            print(f"[오류] 폴더가 존재하지 않습니다: {r}", file=sys.stderr)
            sys.exit(1)
        modpacks.append(
            scan_single_modpack(
                r,
                locale=args.locale,
                coverage_threshold=args.coverage_threshold,
                include_config_mods=args.include_config_mods,
            )
        )

    report = {
        "locale": args.locale,
        "coverage_threshold": args.coverage_threshold,
        "include_config_mods": args.include_config_mods,
        "modpacks": modpacks,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print_summary(report)
    print(f"\n[스캔 리포트 저장 완료] {args.out}")


if __name__ == "__main__":
    main()
