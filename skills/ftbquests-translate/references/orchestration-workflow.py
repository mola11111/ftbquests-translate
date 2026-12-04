"""
Antigravity `run_workflow` template for parallel Minecraft modpack translation.

Handles both:
  - A single huge modpack (hundreds of mods split into balanced batches)
  - Multiple modpacks simultaneously (all pre-scanned into one batch_manifest.json)

Pass via `run_workflow(ScriptPath=..., Args={...})`:
  Args = {
    "workdir": "<abs_path_to_mc_translate_tmp>",
    "rules_path": "<abs_path_to_translation-rules.md>",
    "locale": "ko_kr",
    "language_name": "Korean",
    "wave_size": 6,          # Max concurrent translation worker agents per wave
    "worker_model": "flash", # "flash" for high-throughput parallel batches, "inherit" for top quality
  }
"""

import json
import re
from pathlib import Path

workdir = Path(args["workdir"])
rules_path = Path(args["rules_path"])
locale = args.get("locale", "ko_kr")
language_name = args.get("language_name", "Korean")
wave_size = int(args.get("wave_size", 6))
worker_model = args.get("worker_model", "flash")

manifest = json.loads((workdir / "batch_manifest.json").read_text(encoding="utf-8-sig"))
rules_text = rules_path.read_text(encoding="utf-8-sig")
glossary = json.loads(Path(manifest["glossary_path"]).read_text(encoding="utf-8-sig"))

batches = manifest["batches"]
line_re = re.compile(r"^\[(\d+)\] ?(.*)$")


def select_relevant_glossary(batch_text: str, max_terms: int = 80) -> dict[str, str]:
    """Pick only glossary terms that actually appear in this batch to keep prompts compact."""
    low = batch_text.lower()
    matched = {}
    for en_term, loc_term in glossary.items():
        if en_term.lower() in low:
            matched[en_term] = loc_term
            if len(matched) >= max_terms:
                break
    return matched


def verify_batch_output(in_path: Path, out_path: Path) -> list[str]:
    if not out_path.exists():
        return ["Output file not created"]
    in_lines = in_path.read_text(encoding="utf-8-sig").splitlines()
    out_lines = out_path.read_text(encoding="utf-8-sig").splitlines()
    issues = []
    if len(in_lines) != len(out_lines):
        issues.append(f"Line count mismatch: expected {len(in_lines)}, got {len(out_lines)}")
    seen = set()
    for i, line in enumerate(out_lines, 1):
        m = line_re.match(line)
        if not m:
            issues.append(f"Bad format at line {i}: {line[:50]!r}")
        else:
            seen.add(int(m.group(1)))
    expected_ids = {int(line_re.match(l).group(1)) for l in in_lines if line_re.match(l)}
    missing = sorted(expected_ids - seen)
    if missing:
        issues.append(f"Missing IDs ({len(missing)}): {missing[:10]}")
    return issues


async def translate_one_batch(batch: dict) -> dict:
    batch_id = batch["batch_id"]
    in_path = Path(batch["input_txt"])
    out_path = Path(batch["translated_txt"])

    # Skip already-valid batches (supports resume after interruption!)
    if out_path.exists() and not verify_batch_output(in_path, out_path):
        return {"batch_id": batch_id, "status": "skipped_existing", "lines": batch["line_count"]}

    batch_text = in_path.read_text(encoding="utf-8-sig")
    relevant_glossary = select_relevant_glossary(batch_text)
    labels_str = ", ".join(batch["labels"][:8])

    glossary_block = (
        json.dumps(relevant_glossary, ensure_ascii=False, indent=2)
        if relevant_glossary
        else "(none matched)"
    )

    prompt = (
        f"Translate batch `{batch_id}` ({batch['line_count']} lines) into {language_name} (`{locale}`).\n"
        f"Context / Sources in this batch: {labels_str}\n\n"
        f"1. Read the input file: `{in_path}`\n"
        f"2. Translate every single line following ALL rules below.\n"
        f"3. Write the translated result (exact same line count and `[0001] ` numbering) to: `{out_path}`\n\n"
        f"## Relevant In-Game Glossary (use these exact names when matching items/blocks appear)\n"
        f"```json\n{glossary_block}\n```\n\n"
        f"## Translation Rules\n{rules_text}\n\n"
        f"After writing `{out_path}`, confirm the exact line count matches {batch['line_count']} and finish."
    )

    worker = agent(role=f"Translate {batch_id}", model=worker_model)
    await worker(prompt, schema={"type": "string"})

    issues = verify_batch_output(in_path, out_path)
    if issues:
        # One automatic self-repair turn on the same worker conversation
        fix_prompt = (
            f"Validation of `{out_path}` failed with issues:\n- "
            + "\n- ".join(issues)
            + f"\nPlease fix `{out_path}` so it has all {batch['line_count']} lines with exact `[0001] ` numbering."
        )
        await worker(fix_prompt, schema={"type": "string"})
        issues = verify_batch_output(in_path, out_path)

    del worker
    return {
        "batch_id": batch_id,
        "status": "ok" if not issues else "needs_review",
        "lines": batch["line_count"],
        "issues": issues,
    }


phase(f"Translate {len(batches)} batches in waves of {wave_size}")
all_results = []
for start in range(0, len(batches), wave_size):
    wave = batches[start : start + wave_size]
    log(f"Wave {start // wave_size + 1}: starting {len(wave)} batches ({wave[0]['batch_id']}..{wave[-1]['batch_id']})")
    wave_results = await parallel(wave, translate_one_batch)
    all_results.extend(wave_results)
    ok_count = sum(1 for r in wave_results if r["status"] in ("ok", "skipped_existing"))
    log(f"Wave {start // wave_size + 1} finished: {ok_count}/{len(wave)} OK")

failed = [r for r in all_results if r["status"] != "ok" and r["status"] != "skipped_existing"]
log(f"Completed all waves: {len(all_results) - len(failed)}/{len(all_results)} succeeded, {len(failed)} need review.")
print(json.dumps({"total": len(all_results), "failed": failed}, ensure_ascii=False, indent=2))
