# SA Assistant

把需求簡報（`.pptx`）或需求文件（`.docx`／`.xlsx`）跑過 `system-analysis` skill 的 Discovery 流程，
產出 `SA-page-index.md`、`SA-evidence.yaml`、`SA-questions.md` 與 `SA-questions_v1.docx`。

單機、少數內部人員使用。本機 FastAPI + 瀏覽器操作，不打包 EXE。

## 架構

```
瀏覽器 app/static/index.html      顯示進度、填確認、從指定 checkpoint 重跑
      ↓ HTTP
FastAPI app/main.py               啟動／續跑 graph（背景執行緒），前端輪詢狀態
      ↓
LangGraph app/graph.py            節點順序、interrupt 暫停、SqliteSaver 存檔
      ↓ 每個節點內部
codex CLI (app/llm.py)            skim、五分類、DB 查證 SQL、出題（gpt-6-luna，effort max）
一般程式碼                        ID 編號、計數器、must_resolve_before 推導、檔案輸出
Node 腳本（system-analysis skill）gen-questions-docx.js、validate-evidence.js
query.py                          EBS SQLite 快照查詢
```

SA 規則不在本專案另寫一份：執行時讀 `~/.claude/skills/system-analysis/` 的 `SKILL.md`
與 `references/*.md` 當 system prompt，skill 改了 App 自動跟上。

## 流程（M1）

| # | 節點 | 內容 | 人工介入 |
|---|---|---|---|
| 1 | `entry_gate` | 確認人、日期、來源檔、PROD/TEST；`intent/<代號>.md` 必須存在 | 填表確認 |
| 2 | `ingest` | 建 `docs/sa/run-N/`，複製 snapshot，抽文字（pptx 每頁、docx 每 30 段、xlsx 每工作表一頁），pptx 每頁轉 PNG | 材料損壞即停止 |
| 3 | `skim` | 全篇一次，產 `SA-page-index.md` 與跑／不跑判斷 | 確認是否跑 Discovery |
| 4 | `classify_batch` | 每 10 頁一批五分類，迴圈到最後一批 | 無 |
| 5 | `gap_routing` | unknown 分 db/human/defer；db 類用 `query.py` 查快照 | 無 |
| 6 | `gen_questions` | 產 `SA-questions.md`，預覽確認後產 v1 docx，跑 validator | 預覽確認 |

M2：第二輪回填答案、GATE。M3：平行節點（多模組同時查 DB）。

## 需求

- Python 3.11（`.venv`）
- Node.js（執行 skill 的腳本；skill 的 `scripts/node_modules` 需已 `npm i`）
- PowerPoint（COM 轉每頁 PNG）
- `V:\ClaudeSQLite\`（DB 查證；掛不上時 db 類 unknown 改標 human）
- `codex` CLI 已安裝並 `codex login`（ChatGPT 訂閱，不用 API key）；以 `--ignore-user-config` 執行

## 安裝與啟動

以下為 Windows PowerShell 5.1 語法（不支援 `&&`，用 `;` 分隔）。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\start.bat
```

瀏覽器開 `http://127.0.0.1:8770`。第一次試跑建議先降 effort 省時間與訂閱額度：

```powershell
cd C:pp\sa; $env:SA_EFFORT="low"; .\start.bat
```

## 使用

1. 專案目錄準備 `intent\<代號>.md`（入口 Gate 要求存在）與來源檔。
2. 「新增分析」：專案目錄必須是已存在的完整路徑；來源檔每行一個完整路徑。
3. 入口 Gate：填確認人、選 PROD/TEST、勾選 intent P0 已答完。
4. skim 結果：確認跑或不跑 Discovery（可推翻建議）。
5. 問題單預覽：核可產 v1 docx，或填意見重新產生。
6. 任一 checkpoint 可「從這裡重跑」；節點失敗時按「重跑失敗的節點」。

產出在 `<專案目錄>\docs\saun-N\`。

## 設定

`app/config.py`：skill 路徑、`query.py` 路徑、codex 路徑、模型與 effort（環境變數 `SA_MODEL`／`SA_EFFORT` 可覆寫）、checkpoint DB 位置。
LangSmith 追蹤預設關閉（不設 `LANGCHAIN_TRACING_V2`），資料不送第三方。

## 測試

```powershell
cd C:pp\sa; .\.venv\Scripts\python -m pytest -q --tb=short
```

pytest 暫存目錄設在專案內 `.pytest_tmp`（`pytest.ini`），避開本機 `%TEMP%\pytest-of-*` 權限損壞的目錄。

測試接縫只有一個：`build_graph(deps, checkpointer)`，以假的 LLM 與假的 SQL 執行器注入，
從 graph 的 invoke／resume 驅動整條流程，驗證輸出檔案內容。Node 腳本在測試中實際執行。

## 狀態

M1 開發中。詳細規格見 [docs/spec.md](docs/spec.md)。

| 項目 | 狀態 |
|---|---|
| 流程測試（假 LLM，8 項） | 已驗證：8 passed |
| codex 實呼叫 skim／五分類 schema | 已驗證（effort low） |
| UI 實跑：Gate → ingest → skim（xlsx 範例） | 已驗證，skim 正確判定不跑 Discovery |
| UI 實跑：五分類 → DB 查證 → 出題 → docx | 未驗證 |
| 真實 EBS 專案驗收（effort max，門檻 75/100） | 未驗證 |

已知限制：codex 必須以 `--ignore-user-config` 執行（使用者 `config.toml` 會讓 codex 啟動時 1GB 配置失敗）。
