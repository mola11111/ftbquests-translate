# Minecraft Modpack Translation Rules & Terminology Guide

All worker agents translating batches (`batch_XXXX.txt` → `translated/batch_XXXX.txt`) MUST obey every rule below.

## 1. Structural Integrity (Zero-Error Guarantee)

1. **Exact Line Numbers**: Keep `[0001] ` .. `[0NNN] ` prefixes verbatim, one entry per line. Never skip, merge, reorder, or split lines.
2. **Preserve Leading Spaces**: If the original value starts with a leading space right after `[0001] ` (e.g., `[0001]  &cNew Age` for FTB Quests chapter icon spacing), keep that exact leading space.
3. **Preserve Formatting & Control Codes**:
   - Keep Minecraft color/style codes (`&0`–`&f`, `&k`–`&r`, `§0`–`§f`, `§k`–`§r`) intact and attached to the corresponding translated phrase without adding stray spaces.
   - Keep literal ampersand escapes (`\&`), line breaks (`\n`), URLs, and FTB Quests tags (`{@pagebreak}`, `{image:...}`).
4. **Preserve Placeholders Exactly**:
   - Keep Java/Minecraft `printf` format specifiers (`%s`, `%d`, `%.1f`, `%1$s`, `%2$s`, `%%`) and brace placeholders (`{0}`, `{1}`, `${var}`) with the **exact same count and types**.
   - Never translate keybind/command tokens inside quotes unless they are purely descriptive UI labels.

## 2. Tone & Style by Content Type

| Key / Content Type | Korean Style | Example |
| :--- | :--- | :--- |
| **Items / Blocks / Entities** (`item.*`, `block.*`, `entity.*`) | Concise noun phrase (official MC Korean style) | `Mechanical Press` → `기계식 프레스`, `Refined Coal Coke` → `정제된 석탄 코크스` |
| **Creative Tabs / GUI Titles** (`itemGroup.*`, `container.*`, `gui.*`) | Short noun phrase | `Create: Optical` → `Create: 광학` |
| **Quest Titles** (`*.title`) | Concise action or noun phrase (`~ 제작하기`, `~ 획득하기`) | `Craft a &6Mechanical Press&r` → `&6기계식 프레스&r 제작하기` |
| **Quest Descriptions / Subtitles / Ponder / Tooltips** | Natural, friendly game-guide **해요체** | `Needs to rotate at least &630 RPM&r.` → `작동하려면 최소 &630 RPM&r 이상의 속도로 회전해야 해요.` |
| **Advancements** (`advancement.*.title` / `.description`) | Witty/short title + clear 해요체 or concise imperative description | `Blind Spot` → `사각지대` |

## 3. Shared Glossary Priority

1. Always consult `_mc_translate_tmp/glossary.json` (auto-extracted from already-localized core mods inside the modpack) first so addon items and FTB Quests use the **exact same Korean item/block names** the player sees in-game.
2. Keep universally recognized acronyms, units, and mod brand names natural for Korean Minecraft players:
   - Units/mechanics: `SU`, `RPM`, `FE`, `RF`, `E/t`, `mB`, `JEI`, `REI`, `EMI`, `XP`
   - Mod names: `Create`, `Mekanism`, `Applied Energistics 2 (AE2)`, `Farmer's Delight`, `Botania`, `Thermal`, `Immersive Engineering`, `FTB Quests`, `Curios`
   - Common Create terms: `Water Wheel` → `물레방아`, `Mechanical Press` → `기계식 프레스`, `Mechanical Mixer` → `기계식 믹서`, `Encased Fan` → `케이싱 팬`, `Crushing Wheel` → `분쇄 바퀴`, `Cogwheel` → `톱니바퀴`, `Shaft` → `회전축`, `Depot` → `보관대`, `Basin` → `대야`, `Spout` → `주입기`, `Deployer` → `배치기`, `Blaze Burner` → `블레이즈 버너`, `Andesite` → `안산암`, `Brass` → `황동`, `Ponder` → `생각하기(Ponder)`.
