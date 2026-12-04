# MC Modpack & FTB Quests Translator (Skill & Plugin)

마인크래프트 **모드팩 최상위 폴더**에서 시작해 **FTB Quests**, **외부 언어 파일**, 그리고 **수백 개의 모드 JAR 심층 분석 및 리소스팩 생성**까지 전 과정을 자동화하는 범용 AI 에이전트 스킬(Antigravity 플러그인 겸용)과 Python CLI 도구입니다.

## 주요 기능

1. **모드팩 최상위 폴더 자동 탐색 & 3단계 범위 선택**
   - 시작 시 모드팩을 먼저 스캔하고 요약 리포트를 보여준 뒤, 유저가 원하는 번역 범위를 선택합니다:
     - **모드 1 (`quests`)**: FTB Quests 언어 파일(`en_us.snbt` / `en_us.json`)만 찾아 번역
     - **모드 2 (`loose`)**: 퀘스트 + `config/`, `kubejs/`, `openloader/`, `global_packs/` 내 외부 언어 파일 번역
     - **모드 3 (`resourcepack`)**: `mods/*.jar` 전체를 심층 분석(아이템·블록·엔티티·툴팁·도전과제·Ponder)해 마인크래프트에 바로 적용 가능한 **리소스팩**(`resourcepacks/<모드팩>_ko_kr_patch/` + `pack.mcmeta`, 선택적 `.zip`) 생성
2. **수백 개 모드팩 대응 스마트 필터링 (`scan_modpack.py`)**
   - 언어 파일 없는 라이브러리/코어 JAR 자동 제외 (`SKIP_NO_LANG`)
   - Sodium/Embeddium, Iris/Oculus, FerriteCore, ModernFix, Cloth Config 등 성능·인프라 모드 자동 제외 (`SKIP_KNOWN_LIBRARY`)
   - **실번역률 검증**: JAR 및 기존 리소스팩의 `ko_kr.json`을 검사하되, 영문 복붙 더미 파일에 속지 않고 실제 번역 비율이 90% 이상인 모드만 제외 (`SKIP_ALREADY_LOCALIZED`)
   - **증분(Delta) 번역**: 부분 번역된 모드는 기존 한국어를 유지하고 **누락된 키만** 추출해 토큰과 시간을 절약 (`TRANSLATE_PARTIAL`)
   - **설정·키바인드 전용 모드 자동 필터링** (`SKIP_TECHNICAL_ONLY`, 옵션으로 포함 가능)
3. **자동 용어집 시드 (`glossary.json`)**
   - 이미 번역된 핵심 모드(Create, Mekanism, Farmer's Delight 등)에서 `item.*`/`block.*`/`entity.*` 한영 쌍을 자동 추출해, 애드온 아이템과 퀘스트 지문의 용어를 게임 내 표기와 일관되게 통일합니다.
4. **대규모·다중 모드팩 병렬 오케스트레이션 (`orchestration-workflow.py`)**
   - 수백 개 모드나 **여러 모드팩 폴더를 동시에** 스캔해 균등한 250줄 단위 배치로 분할합니다.
   - Antigravity `run_workflow`(`parallel` + `wave_size` 동시성 제어)로 여러 워커 에이전트를 병렬 실행하며, 중단 후 재개(resume)와 배치 자동 자가 복구(self-repair)를 지원합니다.
5. **무손실 병합 및 일괄 문법 검증 (`manage_lang.py`)**
   - `[0001] ` 번호 매칭, 앞 공백·색상 코드(`&a`, `§6`)·플레이스홀더(`%s`, `%1$s`)·이스케이프(`\"`, `\\`, `\&`) 보존
   - `validate-pack`으로 모든 SNBT/JSON/`pack.mcmeta` 문법과 키 일치를 한 번에 검증합니다.

## 저장소 구조

```text
ftbquests-translate/
├── plugin.json                                        # Antigravity 플러그인 매니페스트
├── README.md
├── LICENSE
├── .gitignore
└── skills/
    └── ftbquests-translate/
        ├── SKILL.md                                   # 범용 모드팩 번역 및 병렬 오케스트레이션 지침서
        ├── references/
        │   ├── translation-rules.md                   # 마인크래프트 한국어 번역 규칙 및 용어 가이드
        │   └── orchestration-workflow.py              # 다중 모드/다중 모드팩 병렬 run_workflow 템플릿
        └── scripts/
            ├── scan_modpack.py                        # 모드팩 심층 스캐너 & 스마트 필터 (다중 루트 지원)
            └── manage_lang.py                         # 단일/배치 추출·병합·리소스팩 빌드·검증 CLI
```

## 설치 방법

### 1. Antigravity 플러그인으로 설치 (권장)

```powershell
# Windows (PowerShell)
git clone https://github.com/mola11111/ftbquests-translate.git "$env:USERPROFILE\.gemini\config\plugins\ftbquests-translate"
```

```bash
# macOS / Linux
git clone https://github.com/mola11111/ftbquests-translate.git ~/.gemini/config/plugins/ftbquests-translate
```

### 2. 단독 스킬로 설치

```powershell
# Antigravity 전역 스킬 경로 (Windows)
Copy-Item -Recurse skills\ftbquests-translate "$env:USERPROFILE\.gemini\config\skills\ftbquests-translate"
```

## 사용 방법

### AI 에이전트에서 실행 (모드팩 최상위 폴더에서 시작)

CurseForge/Prism 등의 **모드팩 최상위 폴더**(또는 여러 모드팩이 들어 있는 `Instances/` 폴더)를 열고 아래처럼 요청하세요.

- `/ftbquests-translate`
- *"이 모드팩 최상위 폴더를 스캔해서 한국어로 번역해 줘"*
- *"PackA와 PackB 모드팩 두 개를 동시에 리소스팩까지 한국어 번역해 줘"*

### CLI 파이프라인 직접 실행

```powershell
# 1. 단일 또는 다중 모드팩 심층 스캔
python skills/ftbquests-translate/scripts/scan_modpack.py "C:\path\to\ModpackA" "C:\path\to\ModpackB" --locale ko_kr

# 2. 선택한 범위(quests | loose | resourcepack)로 번역 배치 & 용어집 생성
python skills/ftbquests-translate/scripts/manage_lang.py prepare-pack --scope resourcepack --batch-size 250

# 3. _mc_translate_tmp/batches/batch_*.txt -> _mc_translate_tmp/translated/batch_*.txt 번역 완료 후 병합
python skills/ftbquests-translate/scripts/manage_lang.py build-pack --zip

# 4. 생성된 모든 퀘스트/언어 파일/리소스팩 일괄 검증
python skills/ftbquests-translate/scripts/manage_lang.py validate-pack
```

## 요구 사항

- Python 3.10 이상 (표준 라이브러리만 사용, 외부 패키지 불필요)

## 라이선스

[MIT License](./LICENSE)
