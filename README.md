# SA Agent

## English

### Overview

SA Agent runs requirement slides (`.pptx`) or requirement documents (`.docx` / `.xlsx` / `.md` / `.txt`) through the Discovery workflow of the `system-analysis` skill, producing `SA-page-index.md`, `SA-evidence.yaml`, `SA-questions.md`, and a question sheet `SA-questions_v1.html` / `.md`. After answers are received, a second round is run from the "fill in answers" page: the GATE is re-run and unresolved questions become v2. It is designed for single-machine use by a small internal team, operated locally through FastAPI and a browser, and is not packaged as an EXE.

### Architecture

Browser -> FastAPI -> LangGraph -> codex/claude CLI

```
Browser app/static/index.html   show progress, fill in confirmations, re-run from a checkpoint
    | HTTP
FastAPI app/main.py             start / resume the graph (background thread), frontend polls status
    |
LangGraph app/graph.py          node order, fan-out, checkpoints (SQLite)
    |
codex / claude CLI app/llm.py   the only LLM gateway: read the SKILL file, call the CLI, validate structured output
```

The SA rules themselves are not copied into this project: at runtime it reads the `system-analysis` skill under `<your-local-path>` (if missing, `entry_gate` reports an error and stops). That skill's `validate_sa.py` also validates the produced evidence.

### Pipeline (M1)

| Node | What it does | LLM |
|---|---|---|
| `entry_gate` | Check that the SKILL file exists and that input / project / output paths are valid | no |
| `ingest` | Parse pptx/docx/xlsx/md/txt into per-page markdown + tables; pptx shape trees also extract SmartArt / group / table text | no |
| `skim` | One call over the full text: classify the document, build the page index, find candidate features / pages | yes |
| `classify_batch` | Classify pages in batches; extract requirement IDs, features, actors, fields, evidence citations | yes (fan-out) |
| `gap_routing` | Decide which GATE checks to run based on document type and features present | no |
| `gen_questions` | Generate questions for unanswered gaps; render the question sheet and evidence | yes |

M1 runs the Discovery workflow only (first-round questions). The round-2 `build_design` step is not implemented yet.

### Requirements

- Python 3.11
- Node.js (`npx` is used to install `codex`; the version is pinned by `CODEX_CLI_VERSION`, currently 0.144.4, so an upgrade cannot silently change behavior)
- PowerPoint COM (pptx -> PDF -> images)
- A local data directory for the SQLite checkpoint DB (`<your-local-path>`, created automatically if missing)
- The `codex` CLI already logged in (no API key needed)

### Quick Start

Windows / PowerShell:

```powershell
cd <your-local-path>\LangGraph_sa
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # edit as needed; not required
```

Start it with `sa_start.bat` (double-click): it activates the venv, frees port 8770, and opens the browser at http://127.0.0.1:8770. From PowerShell you can also run:

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8770
```

Usage: 1. Enter the input document path (a folder or a single file) and the project folder path. 2. Check the project folder. 3. Choose "run full flow" (first round). 4. When the run finishes, review the evidence, question list, and logs. 5. Download / open the question sheet and send it to the customer to fill in. 6. After receiving answers, upload them on the "fill in answers" page to run round 2 and produce v2. 7. To re-run from a checkpoint, select the checkpoint in the frontend and re-run.

### Outputs

| File | Contents |
|---|---|
| `SA-page-index.md` | Page index |
| `SA-evidence.yaml` | Evidence citations |
| `SA-questions.md` | Question list |
| `SA-questions_v1.html` / `.md` | Question sheet for the customer to fill in |
| `SA-questions_v2.html` / `.md` | Unresolved questions after answers are filled in |

### Configuration

Configuration lives in `app/config.py` and can be overridden with environment variables (see `.env.example`). LLM models are configured in `.env` (for example `CODEX_MODEL`, `CLAUDE_MODEL`, `LLM_PROVIDER`). LangSmith tracing is off by default; enable it in `.env` if needed.

### Testing

```powershell
pytest
```

Tests use `build_graph` as the single seam, with fake LLM / SQL dependencies.

### Status

M1 in development. The Discovery first-round flow is implemented; round-2 design generation (`build_design`) is not yet implemented. See the Chinese section below for the verified / unverified table and known limitations.

### License

MIT License. See [LICENSE](LICENSE).

---

## 中文

把需求簡報（`.pptx`）或需求文件（`.docx`／`.xlsx`／`.md`／`.txt`）跑過 `system-analysis` skill 的 Discovery 流程，產出 `SA-page-index.md`、`SA-evidence.yaml`、`SA-questions.md` 與問題單 `SA-questions_v1.html`／`.md`；收到答案後在「回填答案」頁做第二輪，重跑 GATE，未解題目產成 v2。

單機、少數內部人員使用。本機 FastAPI + 瀏覽器操作，不打包 EXE。

### 架構

```
瀏覽器 app/static/index.html    顯示進度、填確認、從指定 checkpoint 重跑
    | HTTP
FastAPI app/main.py             啟動／續跑 graph（背景執行緒），前端輪詢狀態
    |
LangGraph app/graph.py          節點順序、fan-out、checkpoint（SQLite）
    |
codex／claude CLI app/llm.py    唯一 LLM 閘道：讀 SKILL、呼叫 CLI、驗證結構化輸出
```

SA 規則本身不在本專案複製：執行時讀 `<your-local-path>` 下的 `system-analysis` skill（找不到 `entry_gate` 直接報錯停跑）。該 skill 的 `validate_sa.py` 也用來驗證產出的 evidence。

### 流程（M1）

| 節點 | 做什麼 | LLM |
|---|---|---|
| `entry_gate` | 檢查 SKILL 檔存在、輸入／專案／輸出路徑有效 | 否 |
| `ingest` | 解析 pptx/docx/xlsx/md/txt 成逐頁 markdown + 表格；pptx shape tree 另抽 SmartArt／group／table 文字 | 否 |
| `skim` | 全文一次呼叫：分類文件、建 page index、找候選 feature／頁 | 是 |
| `classify_batch` | 逐批分類頁面；抽需求 ID、feature、actor、欄位、evidence 引用 | 是（fan-out） |
| `gap_routing` | 依文件類型與已有 feature 決定跑哪些 GATE 檢查 | 否 |
| `gen_questions` | 對未答 gap 產問題；渲染問題單與 evidence | 是 |

M1 只跑 Discovery（第一輪問題）。第二輪 `build_design` 尚未實作。

### 需求

- Python 3.11
- Node.js（`npx` 用來安裝 `codex`；版本由 `CODEX_CLI_VERSION` 固定，目前 0.144.4，避免升級悄悄改變行為）
- PowerPoint COM（pptx -> PDF -> 圖片）
- 本機資料目錄放 SQLite checkpoint DB（`<your-local-path>`，不存在會自動建立）
- `codex` CLI 已 login（不需要 API key）

### 安裝與啟動

Windows／PowerShell：

```powershell
cd <your-local-path>\LangGraph_sa
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # 視需要編輯；非必要
```

用 `sa_start.bat` 啟動（雙擊）：啟用 venv、釋放 8770 port、開啟瀏覽器到 http://127.0.0.1:8770。也可以在 PowerShell 執行：

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8770
```

### 使用

1. 輸入輸入文件路徑（資料夾或單一檔案）與專案資料夾路徑。
2. 檢查專案資料夾。
3. 選「跑完整流程」（第一輪）。
4. 跑完後檢視 evidence、問題清單與 log。
5. 下載／開啟問題單，寄給客戶填寫。
6. 收到答案後，在「回填答案」頁上傳，做第二輪產出 v2。
7. 要從 checkpoint 重跑，在前端選 checkpoint 後重跑。

### 產出檔案

| 檔案 | 內容 |
|---|---|
| `SA-page-index.md` | 頁面索引 |
| `SA-evidence.yaml` | evidence 引用 |
| `SA-questions.md` | 問題清單 |
| `SA-questions_v1.html`／`.md` | 給客戶填的問題單 |
| `SA-questions_v2.html`／`.md` | 回填答案後未解的問題 |

### 設定

設定在 `app/config.py`，可用環境變數覆寫（見 `.env.example`）。LLM 模型在 `.env` 設定（例如 `CODEX_MODEL`、`CLAUDE_MODEL`、`LLM_PROVIDER`）。LangSmith tracing 預設關閉，需要時在 `.env` 開啟。

### 測試

```powershell
pytest
```

測試以 `build_graph` 為單一接縫，使用假 LLM／SQL。

### 狀態

M1 開發中。Discovery 第一輪流程已實作；第二輪設計產出（`build_design`）尚未實作。已驗證／未驗證與已知限制見 `docs/`。

### 授權

MIT License，見 [LICENSE](LICENSE)。
