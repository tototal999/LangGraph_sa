# Spec：SA Agent M1

## Problem Statement

SA 在 EBS 11i brownfield 專案拿到需求簡報後，要照 `system-analysis` skill 的 Discovery 流程
逐頁區分事實、推論、未知、衝突、現況落差，再查 DB 快照、出問題單。目前只能在 Claude Code
對話裡手動跑：進度靠對話記憶，中斷後難續跑；每一批分類錯了要整段重來；四個計數器、
ID 編號、`must_resolve_before` 推導都靠模型自己記，容易漂移。

## Solution

一個本機網頁工具。SA 選定專案目錄與來源檔後，工具依固定流程逐步執行，在需要人判斷的點
暫停等確認；每一步完成就存檔，關掉重開可從中斷處續跑，也可以回到任一步修正後只從那裡重跑。
AI 只做語意判斷（摘要、分類、寫查詢、出題），編號、計數、推導、檔案輸出、DB 查詢執行由程式碼
處理；產出檔案格式與 skill 一致，並用 skill 自己的 validator 驗證；問題單改為 html＋md（使用者決定，不用 docx）。

## User Stories

1. As an SA, I want to 建立一個分析專案並指定專案目錄，so that 產出寫進該專案的 `docs/sa/`。
2. As an SA, I want to 指定一或多個來源檔（pptx／docx／xlsx／md／txt），so that 分析基準明確。
3. As an SA, I want to 在入口填寫確認人與日期，so that 符合「具名確認來源組合」的 Gate。
4. As an SA, I want to 在入口選擇 PROD 或 TEST，so that DB 查證環境被記錄且中途不變。
5. As an SA, I want 工具在 `intent/<代號>.md` 不存在時由所選 LLM 依來源檔起草初稿（引用逐字比對原文，比對不到的只留註解），入口 Gate 檢查「待確認」標記已刪、「問題」「期望結果」有內容、每題 `[P0]` 有「答：」，so that 沒有經人確認的 intent 不會進 Discovery。intent 在獨立的維護頁（`/intent?id=<專案>`，從入口 Gate 另開分頁）以表單維護（每段「已確認」勾選框＝刪待確認標記，待答問題逐題填答案），存檔時由 `app/intent.py` 依固定格式重產整份檔案；確認人與 DB 環境記在瀏覽器，下次自動帶出。
6. As an SA, I want 工具在入口顯示 `SOURCE_CHANGE_CHECK: MANUAL_REQUIRED` 與來源清單，so that 我知道沒有自動變更偵測。
7. As an SA, I want 來源自動複製到 `docs/sa/run-N/source/`，so that `source_refs` 永遠指向凍結的那一份。
8. As an SA, I want 每次新分析自動取下一個 run 編號，so that 舊 run 的 snapshot 不被覆蓋。
9. As an SA, I want pptx 每頁轉成 PNG，so that 以圖為主的流程頁也能被讀到。
10. As an SA, I want 整份無可引用文字時工具停止並說明是材料問題，so that 材料故障不會變成業務問題。
11. As an SA, I want 工具先全篇 skim 產出 `SA-page-index.md`，so that 有跨批衝突比對的基準。
12. As an SA, I want skim 後看到「跑／不跑」判斷與命中規則，並由我確認，so that 跳過判斷有人負責。
13. As an SA, I want 判定不跑時流程直接結束並保留 page-index，so that 小需求不浪費分析成本。
14. As an SA, I want 五分類每 10 頁一批執行，so that 單次輸入不過大、品質穩定。
15. As an SA, I want 每批分類時帶入同 group 的前批條目，so that 跨批矛盾會被建成 `CON-`。
16. As an SA, I want `FACT-`／`INF-`／`UNK-`／`CON-`／`GAP-` 編號由程式連號產生，so that 重跑或續跑不會撞號。
17. As an SA, I want `current_state_claim` 自動產生一筆 `resolve_by: db` 的 unknown 並填 `verify_by`，so that 簡報聲稱的現況一定被查證。
18. As an SA, I want `must_resolve_before` 由 category 查表推導，so that GATE 判定權不在模型手上。
19. As an SA, I want 每個 unknown 被分流為 db／human／defer，so that 能查 DB 的不拿去問人。
20. As an SA, I want db 類 unknown 由工具產生唯讀 SQL、透過 `query.py` 查快照，so that 查詢自動記錄到 query_log。
21. As an SA, I want 查到結果的 unknown 標 resolved 且 `source_refs` 含 `SRC-DB#`，so that validator 能確認真的查過。
22. As an SA, I want 快照掛不上或查不到時改標 human，so that 不會憑記憶作答。
23. As an SA, I want 非 SELECT 的 SQL 被拒絕執行，so that 不會對快照做寫入。
24. As an SA, I want human 類 unknown 轉成 `SA-questions.md` 題目，Q-id 由程式連號，so that 題號永不重編。
25. As an SA, I want 題目的 priority、reversibility、blocked_artifacts 由 unknown 帶入，so that 技術分類不被模型改寫。
26. As an SA, I want `reversibility: hard` 的題目強制 `recommended_default: null`，so that 不可逆題不出現建議值。
27. As an SA, I want 對外欄位含技術物件名（全大寫底線識別字）時工具要求模型改寫一次、仍含就停止，so that 對外問題單不外流物件名。
28. As an SA, I want 在產問題單前預覽 `SA-questions.md`，so that 我能在對外前把關。
29. As an SA, I want 問題單產成 `SA-questions_v<輪次>.html`／`.md`，產生前用程式檢查 Q-id 重複、不可逆題不得有建議預設、對外欄位不得含技術物件名（原 gen-questions-docx.js 的三項檢查），so that 不用 Word 也守住同樣的規則。
29a. As an SA, I want 在「回填答案」頁逐題填答案（已回答／延後／仍待問，P0 不可延後），存檔後程式依 gate-and-handoff.md 回填 evidence（resolution、status、`SRC-ANS#Q-NNN`、round=2；答案改回待問時 material_change_count +1）、重跑 validator、仍 open 的題目產成 v2（Q-id 不重編、沒有 v3），so that 收到答案後能重判 GATE。現況查證題（resolve_by=db）人工答案只記錄、維持 open，因 validator 規定只能以 SRC-DB# 結案。
30. As an SA, I want 產出後自動跑 `validate-evidence.js` 並顯示 exit code 意義，so that 我知道結構是否正確、GATE 是否 BLOCKED。
31. As an SA, I want 每一步完成都存 checkpoint，so that 關掉程式重開可以續跑。
32. As an SA, I want 看到每個 checkpoint 的清單，so that 我知道流程走到哪。
33. As an SA, I want 選一個 checkpoint「從這裡重跑」，so that 修正某批後不用重跑前面的批次。
34. As an SA, I want 首頁列出所有分析專案與狀態，so that 可以切換專案。
35. As an SA, I want 執行中看到目前節點與錯誤訊息，so that 失敗時知道停在哪。
36. As an SA, I want LLM 呼叫失敗時該節點報錯而不是寫入半套 evidence，so that 重跑時狀態乾淨。
37. As an SA, I want SA 規則直接讀 skill 檔，so that skill 更新後工具不需要改。
38. As an SA, I want LLM 走 codex CLI 的 ChatGPT 訂閱登入，so that 不需管理 API key。
39. As an SA, I want 抽樣資料列不寫進 evidence，so that 敏感資料不進 `docs/sa/`。
40. As an SA, I want 建立專案時專案目錄不存在或不是完整路徑就被擋下，so that 產出不會寫到工具自己的目錄。
41. As a 維護者, I want 所有流程測試透過單一接縫用假 LLM 驅動，so that 測試不花 API 費用且可重現。

## Implementation Decisions

- 技術棧：Python 3.11、FastAPI、LangGraph + `langgraph-checkpoint-sqlite`、codex CLI、
  python-pptx、python-docx、openpyxl、pywin32（PowerPoint COM）。前端單一 HTML + 原生 JS，無 build。
- 不使用 LangChain 的 model 包裝，節點透過 `codex exec` 呼叫模型（stdin 傳 prompt、`-i` 附圖）；
  結構化輸出用 `--output-schema`（Pydantic schema 轉 strict 格式），回傳再以 Pydantic 驗證。
  固定加 `--ignore-user-config`、`-s read-only`、`--ephemeral`，隔離使用者的 Codex 設定。
- 模型：建專案時選 LLM，預設 Claude。codex 預設 `gpt-6.1-luna`、reasoning effort `max`；Claude 走 claude CLI（訂閱登入）預設 `claude-sonnet-5-5`。名稱集中在設定模組，可用環境變數 `SA_MODEL`／`SA_EFFORT`／`SA_CLAUDE_MODEL` 覆寫。
- SA 規則來源：執行時讀 skill 目錄的 `SKILL.md` 與 `references/*.md`，組成固定 prompt 前段。每個節點只把自己需要的 state 片段放進 user message，不累積對話歷史，
  不使用 `MessagesState`。
- 依賴注入：graph 建構函式接收 `Deps`（LLM 呼叫、SQL 執行、Node 腳本執行），測試以假物件替換。
- Graph state（TypedDict）主要欄位：專案設定（workspace、代號、來源、env、確認人）、
  `run`、`attempt`、`pages`（頁碼、文字、PNG 路徑）、`page_index`、`skim` 判斷、
  `batches` 與目前批次索引、`evidence`（五分類）、`questions`、`validator` 結果。
- 節點與邊：`entry_gate → ingest → skim → (不跑則 END) → classify_batch ⟲ → gap_routing →
  gen_questions → END`。`entry_gate`、`skim`、`gen_questions` 以 `interrupt` 暫停。
- 模型只回傳「內容」，不回傳 ID：五分類結果以陣列回傳，程式依序配號並合併；`source_refs`
  由模型回頁碼、程式組成 `SRC-PPT#slide-NNN`（docx 為 `SRC-DOC#<檔名>#p-NNN`）。
- 批次切點由程式計算（每 10 頁），不交給模型。
- DB 查證兩步：一次呼叫為所有 db 類 unknown 產生 SQL → 程式逐條執行（只允許 SELECT，
  強制 LIMIT）→ 一次呼叫判讀結果，回傳 resolved／human 與事實陳述。
- Checkpointer：`SqliteSaver`，一個分析專案一個 `thread_id`。重跑用 `get_state_history`
  取得 checkpoint，以該 checkpoint 的 config 續跑。
- Web API：建立專案、列出專案、取得狀態（目前節點、interrupt 內容、錯誤）、送出 resume 值、
  列出 checkpoint、從 checkpoint 重跑、刪除專案（執行中回 409；只刪登記與 checkpoint）、
  讀寫 intent 表單；專案狀態附 `outputs`（run 目錄下 5 項產出是否存在、作用、路徑）。graph 在背景執行緒執行，前端輪詢。
- LLM：每種 LLM 各建一個 graph、共用同一個 checkpoint DB；專案用哪個記在 `projects.json` 的 `llm`。
- intent 表單：P0 題目不可刪除（要刪先改成 P1）；空題目的 P0 也保留並提示。
- xlsx 來源：每個工作表一頁（超過 40 列再切），ref 為 `SRC-XLS#<檔名>#sheet-<工作表>`；只讀儲存格值，不讀圖片與圖表。
- md／txt 來源：非空行每 30 行一頁，ref 同 docx 為 `SRC-DOC#<檔名>#p-NNN`；先以 UTF-8 解碼，失敗改 cp950。
- 檔案輸出：`docs/sa/run-N/source/`、`docs/sa/run-N/attempt-1/`（page-index、evidence、
  questions.md）、`docs/sa/run-N/SA-questions_v1.docx`。同一 attempt 內就地更新。
- 不自動變更偵測：入口一律顯示 `MANUAL_REQUIRED`。

## Testing Decisions

- 好的測試只驗外部行為：給定來源檔與假 LLM 回應，驅動 graph 走完流程，檢查產出檔案內容、
  interrupt 出現的位置、validator exit code；不測節點內部函式。
- 唯一接縫：`build_graph(deps, checkpointer)`。測試用記憶體 checkpointer、臨時 workspace、
  以 python-pptx 產生的小型 pptx fixture。
- 必測：ID 連號與跨批不撞號；`current_state_claim` 自動產生 db unknown；`must_resolve_before`
  推導；hard 題 default 為 null；技術物件名擋下；非 SELECT SQL 拒絕；skim 判定不跑時結束；
  intent 未通過內容檢查時入口拒絕；從中間 checkpoint 重跑只重跑之後的節點。
- Node 腳本（validator、docx 產生器）在測試中實際執行，確認產出通過 skill 自己的檢查。
- 業務正確性驗收：以一份歷史專案簡報實跑，與人工 SA 產出比對，門檻 75/100、資料準確性權重 70%。

## Out of Scope

- 第二輪（回填答案、v2 問題單）與 GATE 放行流程（M2）。
- 平行節點、多 agent 審查（M3）。
- pptx 雙 hash 自動變更偵測（`slide-hash.js` 未實作）。
- 連線 Oracle 查資料值（只查 SQLite 結構快照）。
- 打包 EXE、多人部署、登入權限。
- Jev／TypeSafe 整合。

## Further Notes

- 問題單 docx 對外，凍結規則沿用 skill：已存在的輸出不覆蓋，`issued/` 不寫入。
- skill 的 `scripts/node_modules` 必須已安裝，否則 docx 與 validator 步驟失敗。
