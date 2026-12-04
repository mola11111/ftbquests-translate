---
name: ftbquests-translate
description: >-
  Universal Minecraft modpack localization skill started from a modpack root
  folder (or across multiple modpacks simultaneously). Scans FTB Quests, loose
  lang files, and mods/*.jar archives, filters out libraries and already-translated
  mods across 100s of JARs, lets the user choose translation scope (Quests only,
  Quests + loose lang files, or Deep JAR scan + Resource Pack generation),
  orchestrates parallel batch translation, builds ready-to-use resource packs,
  and validates every output file end-to-end. Use whenever the user asks to
  translate a Minecraft modpack, FTB Quests, mod lang files, or generate a
  Korean (or other locale) translation resource pack.
---

# Universal Minecraft Modpack Translator

Start this skill from a **Minecraft modpack root folder** (e.g., `Instances/<ModpackName>/` containing `mods/`, `config/`, `resourcepacks/`) — or from a parent directory / explicit list of **multiple modpack roots** for simultaneous multi-modpack translation.

If invoked directly inside `config/ftbquests/quests/lang/`, automatically walk up to detect the modpack root (or run single-file mode if only a quest lang folder exists).

## Bundled Tools & References

- Scanner & smart filter: [scripts/scan_modpack.py](./scripts/scan_modpack.py)
- Extractor, batch planner, resource pack builder & validator: [scripts/manage_lang.py](./scripts/manage_lang.py)
- Translation & terminology rules: [references/translation-rules.md](./references/translation-rules.md)
- Parallel orchestration workflow (`run_workflow`): [references/orchestration-workflow.py](./references/orchestration-workflow.py)

---

## Step 1: Scan Modpack Root(s) & Filter Unnecessary Mods

First, discover all target modpack roots:
- Single modpack: current working directory (contains `mods/` or `config/`).
- Multiple modpacks: if the user named several modpacks or opened an `Instances/` parent directory containing multiple modpack subdirectories, pass all selected roots to `scan_modpack.py` at once.

Run the scanner (replace `<SKILL_DIR>` with this skill's absolute directory path):

```powershell
python "<SKILL_DIR>/scripts/scan_modpack.py" <root1> [root2 ...] --locale ko_kr --out _mc_translate_tmp/scan_report.json
```

What `scan_modpack.py` automatically filters out (essential for 200–500+ modpacks):
1. **`SKIP_NO_LANG`**: Pure library/core/ASM/mixin JARs with no `en_us` language file.
2. **`SKIP_KNOWN_LIBRARY`**: Performance, shader, and infrastructure mods (Sodium/Embeddium, Iris/Oculus, FerriteCore, ModernFix, Architectury, Cloth Config, Spark, etc.).
3. **`SKIP_ALREADY_LOCALIZED`**: Mods whose `ko_kr.json` (inside the JAR or existing `resourcepacks/`) already has `>= 90%` *actual* non-English translation coverage (detects and rejects English copy-paste dummy `ko_kr.json` files!).
4. **`SKIP_TECHNICAL_ONLY`**: Mods with zero gameplay keys (only config/keybind/debug strings). Override with `--include-config-mods` only if the user asks.
5. **`TRANSLATE_PARTIAL` (Delta Mode)**: Partially translated mods (`1%–89%`) extract **only missing/untranslated keys** while preserving existing Korean translations.
6. **Auto Glossary Seed**: Collects verified `en_us → ko_kr` item/block/entity names from already-localized core mods so all addon items and FTB Quests match in-game names.

---

## Step 2: Ask the User to Choose Translation Scope

Present a concise summary of the scan results (found quest files, loose lang files, total JARs vs. how many actually need translation after filtering, and estimated missing keys), then ask the user with **`ask_question`** to choose their mode:

1. **퀘스트만 번역 (`quests`)** — Find and translate FTB Quests language files (`config/ftbquests/quests/lang/en_us.snbt` or `en_us.json` → `ko_kr.*`).
2. **퀘스트 + 외부 언어 파일 번역 (`loose`)** — Translate FTB Quests plus unpacked/external `en_us.json` files in `config/`, `kubejs/assets/`, `openloader/`, and `global_packs/`.
3. **모드 JAR 심층 분석 + 리소스팩 생성 (`resourcepack`)** — Deeply inspect every filtered `mods/*.jar` (items, blocks, entities, tooltips, advancements, Ponder) and generate a ready-to-enable Minecraft Resource Pack under `resourcepacks/<Modpack>_ko_kr_patch/` (plus FTB Quests & loose lang files).

If the user selected `resourcepack` on a huge modpack (e.g., 50+ untranslated mods), optionally confirm:
- Whether to translate all filtered mods or focus on specific top mods (`--mods modid1,modid2`), and
- Whether to also bundle a `.zip` resource pack (`--zip`).

---

## Step 3: Prepare Balanced Translation Batches & Shared Glossary

Run `prepare-pack` using the user's chosen `--scope`:

```powershell
python "<SKILL_DIR>/scripts/manage_lang.py" prepare-pack --report _mc_translate_tmp/scan_report.json --scope <quests|loose|resourcepack> --workdir _mc_translate_tmp --batch-size 250
```

This creates:
- `_mc_translate_tmp/batches/batch_0001.txt`, `batch_0002.txt`, ... (each numbered `[0001] `..`[0250] `, grouped across small mods or split across huge mods/quests, even spanning multiple modpacks in one unified manifest).
- `_mc_translate_tmp/glossary.json` (shared in-game item/block glossary).
- `_mc_translate_tmp/batch_manifest.json` (exact slot-to-file mapping for lossless reassembly).

---

## Step 4: Orchestrate Translation (Parallel Scaling)

Always read [references/translation-rules.md](./references/translation-rules.md) before translating.

Choose the execution strategy based on batch count in `batch_manifest.json`:

### Case A: Small Workload (1–3 batches, ≤ ~750 lines)
Translate each batch directly in-turn (reading `batches/batch_XXXX.txt`, consulting matching terms in `glossary.json`, writing `translated/batch_XXXX.txt`), keeping every rule in `references/translation-rules.md`.

### Case B: Large Modpack (4+ batches, 100s of mods) or Multiple Modpacks Simultaneously
**Use `run_workflow` for parallel orchestration** so dozens or hundreds of batches across one or multiple modpacks translate concurrently without overflowing context:

1. Invoke `run_workflow` with `ScriptPath` pointing to `<SKILL_DIR>/references/orchestration-workflow.py` and `Args`:
   ```json
   {
     "workdir": "<abs_path_to_mc_translate_tmp>",
     "rules_path": "<abs_path_to_translation-rules.md>",
     "locale": "ko_kr",
     "language_name": "Korean",
     "wave_size": 6,
     "worker_model": "flash"
   }
   ```
2. How the workflow orchestrates safely at scale:
   - Splits all batches (across all mods and all modpacks) into **bounded concurrency waves** (`wave_size` concurrent workers at a time, default `6`).
   - Injects **only the glossary terms that appear in each batch** (compact prompt, high terminology consistency).
   - **Resumable**: automatically skips batches whose `translated/batch_XXXX.txt` already exists and passes validation.
   - **Self-healing**: validates line counts and `[0001] ` IDs after each worker finishes and runs an automatic repair turn on the same worker if any line is missing or malformed.
3. **Fallback when `run_workflow` is unavailable**: Launch `invoke_subagent` workers in parallel waves of 4–6 batches, each assigned one `batch_XXXX.txt` → `translated/batch_XXXX.txt`, wait for each wave to complete, and proceed to the next wave.

If any batches remain marked `needs_review` after the workflow completes, inspect and fix them before building.

---

## Step 5: Build Outputs (Quests + Loose Lang + Resource Pack) & Validate

1. Assemble all translated files and generate `pack.mcmeta` + `assets/<modid>/lang/ko_kr.json` inside each modpack's `resourcepacks/<Modpack>_ko_kr_patch/` directory:

```powershell
python "<SKILL_DIR>/scripts/manage_lang.py" build-pack --workdir _mc_translate_tmp [--zip]
```

2. Run full syntax, key-parity, placeholder, and `pack.mcmeta` validation across all generated files and modpacks:

```powershell
python "<SKILL_DIR>/scripts/manage_lang.py" validate-pack --workdir _mc_translate_tmp
```

3. If `validate-pack` reports any error, fix the corresponding batch in `_mc_translate_tmp/translated/`, re-run `build-pack`, and re-run `validate-pack` until it passes with **0 errors**.

---

## Step 6: Cleanup & Final Report

1. Remove `_mc_translate_tmp` once `validate-pack` passes (unless the user asked to keep intermediate files for future incremental updates).
2. Report concisely to the user:
   - Per modpack: translated quest files, loose lang files, and generated resource pack path (`resourcepacks/<Modpack>_ko_kr_patch/`).
   - Stats: total JARs scanned, skipped (already translated / library / technical-only), translated mods (full vs. delta), total translated keys, and `validate-pack` pass confirmation.
   - Reminder (for `resourcepack` mode): enable the generated `<Modpack>_ko_kr_patch` pack in **Minecraft → Options → Resource Packs** (placed at the top of the active list).
