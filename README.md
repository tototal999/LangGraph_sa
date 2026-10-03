# SA Agent

把需求簡報（`.pptx`）或需求文件（`.docx`／`.xlsx`／`.md`／`.txt`）跑過 `system-analysis` skill 的 Discovery 流程，
產出 `SA-page-index.md`、`SA-evidence.yaml`、`SA-questions.md` 與問題單 `SA-questions_v1.html`／`.md`；
收到答案後在「回填答案」頁做第二輪，重跑 GATE，未解題目產成 v2。

單機、少數內部人員使用。本機 FastAPI + 瀏覽器操作，不打包 EXE。

## 架構

```
瀏覽器 app/static/index.html      顯示進度、填確認、從指定 checkpoint 重跑
      ↓ HTTP
FastAPI app/main.py               啟動／續跑 graph（背景執行緒），前端輪詢狀態
      ↓
LangGraph app/graph.py            節點順序、interrupt 暫停、SqliteSaver 存檔
      ↓ 每個節點內部
codex CLI 或 claude CLI (app/llm.py)  intent 起草、skim、五分類、DB 查證 SQL、出題（建專案時選，預設 Claude Sonnet 5.5；codex gpt-6.1-luna effort max）
一般程式碼                        ID 編號、計數器、must_resolve_before 推導、問題單 md／html、第二輪回填、檔案輸出
Node 腳本（system-analysis skill）validate-evidence.js（gen-questions-docx.js 已不使用）
query.py                          EBS SQLite 快照查詢
```

SA 規則不在本專案另寫一份：執行時讀 `~/.claude/skills/system-analysis/` 的 `SKILL.md`
與 `references/*.md` 當 system prompt，skill 改了 App 自動跟上。

## 流程（M1）

| # | 節點 | 內容 | 人工介入 |
|---|---|---|---|
| 1 | `entry_gate` | intent 不存在先由所選 LLM 起草；確認人、日期、來源檔、PROD/TEST；intent 待確認標記已刪、P0 都有「答：」 | 填表確認 |
| 2 | `ingest` | 建 `docs/sa/run-N/`，複製 snapshot，抽文字（pptx 每頁、docx 每 30 段、xlsx 每工作表一頁、md／txt 每 30 行），pptx 每頁轉 PNG | 材料損壞即停止 |
| 3 | `skim` | 全篇一次，產 `SA-page-index.md` 與跑／不跑判斷 | 確認是否跑 Discovery |
| 4 | `classify_batch` | 每 10 頁一批五分類，迴圈到最後一批 | 無 |
| 5 | `gap_routing` | unknown 分 db/human/defer；db 類用 `query.py` 查快照 | 無 |
| 6 | `gen_questions` | 產 `SA-questions.md`，預覽確認後產 v1 問題單（html＋md），跑 validator | 預覽確認 |

第二輪（回填答案、重跑 GATE、v2 問題單）不在 graph 內，由「回填答案」頁直接處理檔案。M3：平行節點（多模組同時查 DB）。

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
.\sa_start.bat
```

瀏覽器開 `http://127.0.0.1:8770`。第一次試跑建議先降 effort 省時間與訂閱額度：

```powershell
cd C:\app\sa; $env:SA_EFFORT="low"; .\sa_start.bat
```

## 使用

1. 專案目錄準備來源檔；`intent\<代號>.md` 不存在時，建專案會由所選 LLM 依來源檔自動起草。
2. 「新增分析」：專案目錄必須是已存在的完整路徑；來源檔每行一個完整路徑；選分析用的 LLM（預設 Claude）。
3. 入口 Gate：按「開啟 intent 維護頁」（另開分頁），在表單逐段勾「已確認」、補「問題」與「期望結果」、P0 每題填答案（P0 不可刪除，
   判斷錯了先改成 P1 才能刪）；存檔後回主畫面，Gate 會重新檢查；填確認人、選 PROD/TEST，按「確認，開始」。
   確認人與 DB 環境記在瀏覽器，下次自動帶出。intent 一律在網頁表單維護。
4. skim 結果：確認跑或不跑 Discovery（可推翻建議；按了不跑之後想改，從 Checkpoint 表 `skim_review` 那列「從這裡重跑」）。
5. 問題單預覽：核可產 v1 問題單（`SA-questions_v1.html` 用瀏覽器開或列印、`.md` 貼郵件），或填意見重新產生。
   答案回來後按「下一步」區塊的「開啟回填答案頁」：每題選已回答／延後（P0 不可）／仍待問，按「存檔並重新驗證」。
   程式把答案寫進 `SA-evidence.yaml`（`SRC-ANS#Q-xxx`）、重跑 validator，未解題目產成 v2；沒有 v3。
   現況查證題（對應 DB 查證的未知）人工答案只記錄，維持待查證；衝突不能在回填頁處理。
6. 任一 checkpoint 可「從這裡重跑」；節點失敗時按「重跑失敗的節點」。
7. 建錯的專案按狀態區的「刪除專案」：移除專案登記與 checkpoint，專案目錄下已產出的檔案保留；執行中不能刪。

狀態區的流程條以 1～9 編號加中文說明：灰底 ✓＝已完成、實心綠＝目前這一步、白底＝還沒到、
虛線框＝要你確認的步驟、刪除線＝判定不跑 Discovery 未執行。

產出在 `<專案目錄>\docs\sa\run-N\`，畫面「產出檔案」區塊逐項列出是否已產生、作用與完整路徑：

| 檔案 | 作用 |
|---|---|
| `source\` | 來源快照；原檔之後被改，分析仍以這份為準 |
| `attempt-1\SA-page-index.md` | 每頁摘要與實體，加上 skim 的跑／不跑判定與命中規則 |
| `attempt-1\SA-evidence.yaml` | 事實、推論、未知、衝突、現況落差，每條附來源頁；之後寫規格的依據 |
| `attempt-1\SA-questions.md` | 問題單文字版，供畫面預覽與修改 |
| `SA-questions_v1.html`／`.md` | 問題單 v1，核可後產生；html 用瀏覽器開或列印 |
| `attempt-1\SA-answers.yaml` | 第二輪回填的每題處理方式與答案 |
| `attempt-1\SA-round2.yaml` | 第二輪最近一次驗證結果 |
| `SA-questions_v2.html`／`.md` | 第二輪後仍未解的題目，Q-id 沿用 v1 |

## 設定

`app/config.py`：skill 路徑、`query.py` 路徑、codex 與 claude 執行檔路徑、模型與 effort
（環境變數 `SA_MODEL`／`SA_EFFORT`／`SA_CLAUDE_MODEL` 可覆寫）、checkpoint DB 位置。
UI 配色沿用 `C:\auto_to_excel_MA\webapp\static\theme.css` 的 SUNON_STYLE。
LangSmith 追蹤預設關閉（不設 `LANGCHAIN_TRACING_V2`），資料不送第三方。

## 測試

```powershell
cd C:\app\sa; .\.venv\Scripts\python -m pytest -q --tb=short
```

pytest 暫存目錄設在專案內 `.pytest_tmp`（`pytest.ini`），避開本機 `%TEMP%\pytest-of-*` 權限損壞的目錄。

測試接縫只有一個：`build_graph(deps, checkpointer)`，以假的 LLM 與假的 SQL 執行器注入，
從 graph 的 invoke／resume 驅動整條流程，驗證輸出檔案內容。Node 腳本在測試中實際執行。

## 狀態

M1 開發中。詳細規格見 [docs/spec.md](docs/spec.md)。

| 項目 | 狀態 |
|---|---|
| 流程測試（假 LLM，11 項） | 已驗證：11 passed |
| codex 實呼叫 skim／五分類 schema | 已驗證（effort low） |
| UI 實跑：Gate → ingest → skim（xlsx 範例） | 已驗證，skim 正確判定不跑 Discovery |
| Claude（Sonnet 5.5）實呼叫 intent 起草 | 已驗證（隔離目錄，md 來源） |
| UI 實跑：intent 起草 → 維護頁 → Gate → skim（RAG2a，md 來源，Claude） | 已驗證 |
| Claude 跑五分類 → DB 查證 → 出題（RAG2a） | 已驗證：37 事實、22 未知、20 題，停在審核問題單 |
| 第二輪回填（RAG2a 複本：P0 答完 → GATE PASS，v2 剩 14 題） | 已驗證 |
| Claude 讀 pptx 截圖 | 未驗證 |
| 真實 EBS 專案驗收（effort max，門檻 75/100） | 未驗證 |

已知限制：
- codex 必須以 `--ignore-user-config` 執行（使用者 `config.toml` 會讓 codex 啟動時 1GB 配置失敗）。
- claude 直接呼叫 `claude.exe`，不經 `claude.cmd`（cmd.exe 會弄壞 JSON 引號）。
- intent 表單存檔會依固定格式重產整份檔案，表單以外的自訂內容（小標題、自寫註解）會消失。
