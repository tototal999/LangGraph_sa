# SA Agent — 流程文件

SA Agent 是本機網頁工具，照 `system-analysis` skill 的 Discovery 流程分析需求文件，產出分析證據、問題單與 SA 文件。
服務啟動：執行 `sa_start.bat`，瀏覽器開 `http://127.0.0.1:8770`。規格見 `docs/spec.md`，操作說明見 `README.md`。

本檔是流程圖的唯一來源；改了流程就改這裡，再用 md2html 重產 `index.html`，和程式碼同一次 commit。

## 系統架構

架構圖：[architecture/sa-agent-architecture.html](architecture/sa-agent-architecture.html)，用瀏覽器開啟。

SA 從網頁操作，請求進 `main.py` 後分兩條路：第一輪交給 `graph.py` 在背景執行緒跑 LangGraph，checkpoint 存在 `data/checkpoints.db`；第二輪的回填答案與比對 intent 由 `round2.py`／`intent_check.py` 直接改檔，不經過 LangGraph。兩條路都透過 `llm.py` 呼叫本機的 claude.exe 或 codex CLI，prompt 併入 `system-analysis` skill 的 SKILL.md，產出都寫進專案目錄的 `docs/sa/run-N/`。EBS 現況查證只讀本機 SQLite 快照。

圖的來源是 `architecture/sa-agent.architecture.json`，每個元件附程式碼行號。程式架構改了就改 JSON，再用 archify 的 `finalize` 重產 HTML；同目錄的 `*-architecture.*.json` 是驗證收據，不進版控。

## 全部流程（ASCII）

這張圖回答：從建專案到交棒下游，每一步由誰做、產出什麼、在哪裡會被擋。第一輪在 LangGraph 內執行，第二輪由網頁直接改檔。

```text
 ┌───────────────────────────────────────────────┐
 │ 建專案（網頁）                                │
 │ 名稱／專案目錄／代號／LLM（codex|claude）／來源檔│
 └──────────────────────┬────────────────────────┘
                        v
=================== 第一輪：LangGraph（每步存 checkpoint，可從任一步重跑） ===================
                        v
 ┌────────────────────────────────────────────────────────────┐
 │ 1. entry_gate 入口 Gate                                    │
 │   intent 不存在 → LLM 起草初稿                             │
 │   intent 維護頁：逐段勾已確認                              │
 │     逐段勾選 ............ 一般已確認                       │
 │     「全部已確認」帶入 ... 存「全選帶入」標記（Gate 照放行）│
 │     點橘色標籤 .......... 清除標記                         │
 │   填確認人＋DB 環境（prod/test）；檢查來源檔               │
 └──────────────────────┬─────────────────────────────────────┘
                        v
 ┌────────────────────────────┐
 │ 2. ingest                  │ 來源快照 → docs/sa/run-N/source/
 │                            │ evidence 骨架（SRC-DOC/PPT、SRC-DB、SRC-ANS）
 └──────────────────────┬─────┘
                        v
 ┌────────────────────────────┐
 │ 3. skim 全篇速讀           │ → SA-page-index.md
 └──────────────────────┬─────┘
                        v
 ┌────────────────────────────┐  不跑
 │ 4. skim_review（人）       ├──────> 結束（可從 checkpoint 重跑）
 └──────────────────────┬─────┘
                        │ 跑
                        v
 ┌────────────────────────────┐
 │ 5. classify_batch ⟲ 每批   │ 五分類 FACT／INF／UNK／CON／GAP
 │                            │ CON.must_resolve_before 由 category 查表
 └──────────────────────┬─────┘
                        v
 ┌────────────────────────────┐
 │ 6. gap_routing             │ UNK 分流 db／human／defer
 │                            │ db 題查 SQLite 快照 → resolved＋SRC-DB#
 └──────────────────────┬─────┘
                        v
 ┌────────────────────────────┐
 │ 7. gen_questions           │ → SA-questions.md（Q-id）
 └──────────────────────┬─────┘
                        v
 ┌────────────────────────────┐  退回＋意見
 │ 8. questions_review（人）  ├─────────┐
 │                            │<────────┘ 重新產生
 └──────────────────────┬─────┘
                        │ 核可
                        v
 ┌────────────────────────────┐
 │ 9. finalize                │ 問題單 v1（md／html）＋validator
 └──────────────────────┬─────┘
                        v
 ┌────────────────────────────┐
 │ 10. report（SA 文件）      │ SA-report.md／.html，每次驗證後重產
 │                            │ 摘要含「intent 確認方式」
 └──────────────────────┬─────┘
                        v
            [可選] 標記已發出 v1 → issued/（v1 之後不得重產）
                        │
=================== 第二輪：網頁直接改檔（不進 LangGraph） ===================
                        v
 ┌────────────────────────────────────────────────────────────┐
 │ 回填答案頁                                                 │
 │   題目：已回答／延後（P0 不可）／仍待問                    │
 │   衝突：已釐清／仍待問（不可延後）                         │
 │   「下一個待處理（N）」→ 跳到未處理 P0／衝突／缺內容       │
 │   存檔前列出改動；已回答／延後 → 仍待問                    │
 │     標「會記為推翻答案」（material_change_count +1），確認 │
 └──────────────────────┬─────────────────────────────────────┘
                        v
 ┌────────────────────────────────────────────────────────────┐
 │ round2.run                                                 │
 │   v2 已發出 → 拒絕，不寫檔                                 │
 │   回填 evidence → validator → v2（只列仍 open 題）         │
 │   intent 比對衝突已釐清 → 回寫 intent 決議紀錄             │
 │   重產 SA 文件                                             │
 └──────────────────────┬─────────────────────────────────────┘
                        v
 ┌────────────────────────────────────────────────────────────┐
 │ 比對 intent（按鈕，背景跑 LLM）                            │
 │   輸入：intent 全文＋已回答／延後／已釐清的回覆            │
 │   intent 快照 → run-N/source/intent/（SRC-INTENT）         │
 │   候選逐筆決定：                                           │
 │     確認是衝突 → 新 CON ──────────────┐                    │
 │     不算衝突（寫理由）→ evidence 不動  │                   │
 └──────────────────────┬────────────────│───────────────────┘
                        │                └──> 回到回填頁衝突區釐清
                        v
                ┌──────────────┐  是
                │ 還要補答案？ ├──────> 回到回填答案頁（存檔後要重新比對）
                └──────┬───────┘
                       │ 否
                       v
        ┌─────────────────────────────────────┐
        │ 標記已發出 v2？                     │
        │   答案改過未比對，或候選未決定 → 409│
        │   發出後回填頁唯讀                  │
        └──────────────┬──────────────────────┘
                       v
                ┌──────────────┐  否
                │ GATE PASS？  ├──────> P0 仍無答案 → 開 spike（沒有 v3）
                └──────┬───────┘
                       │ 是
                       v
        交棒：SA/impact → /spec（SD-spec.md）
```

已知缺口：gap_routing 直接判成 defer 的 UNK 不在 `SA-answers.yaml`，比對 intent 讀不到。ERP_board 的 UNK-008（互動功能與瀑布流）因此沒有被抓到。

## 業務流程 As-Is / To-Be

這張圖回答：導入 SA Agent 之前 SA 怎麼做 Discovery，導入後哪些步驟換成工具做、哪些仍由人決定。

### As-Is：在 Claude Code 對話裡手動跑

```mermaid
flowchart TD
  A1[SA 拿到需求簡報] --> A2[在對話裡請模型逐頁分類]
  A2 --> A3{分類有錯?}
  A3 -->|是| A2
  A3 -->|否| A4[模型自己記 ID、計數器、must_resolve_before]
  A4 --> A5[SA 手動查 DB、產 docx 問題單]
  A5 --> A6[收到答案，SA 手動改 SA-evidence.yaml、重跑 validator]
  A6 --> A7{對話中斷?}
  A7 -->|是| A8[靠對話記憶重建進度]
  A8 --> A2
  A7 -->|否| A9[交棒下游]
  style A3 fill:#ffd7d7
  style A4 fill:#ffd7d7
  style A6 fill:#ffd7d7
  style A8 fill:#ffd7d7
```

紅色：導入後拿掉的痛點。分類錯了要整段重來、編號與計數靠模型記、答案手動改檔、中斷後難續跑。

### To-Be：SA Agent

```mermaid
flowchart TD
  B1[SA 在網頁建專案、選來源檔] --> B2[入口 Gate：SA 確認 intent 與 DB 環境]
  B2 --> B3[工具逐頁速讀，SA 決定要不要分析]
  B3 --> B4[工具分批五分類，每批存 checkpoint]
  B4 --> B5[工具查 DB 快照、出問題單，SA 核可]
  B5 --> B6[工具驗證，產出或更新 SA 文件]
  B6 --> B7{GATE PASS?}
  B7 -->|否| B8[SA 在回填頁填答案，工具回填、出 v2]
  B8 --> B6
  B7 -->|是| B9[交棒 SA/impact → /spec]
  style B4 fill:#d7f0c2
  style B5 fill:#d7f0c2
  style B6 fill:#d7f0c2
  style B8 fill:#d7f0c2
```

綠色：改由工具做的步驟。SA 文件在每次驗證後都會重產，GATE BLOCKED 時也有；第一輪就 PASS 的專案不經過回填。編號、計數器、`must_resolve_before` 由程式依表推導；任一步出錯從 checkpoint 那一步重跑，不用整段重來。

## 跨模組時序：第一輪（LangGraph）

這張圖回答：一個專案從建立到產出 SA 文件，哪個元件呼叫誰、狀態存在哪、失敗時從哪裡續跑。

```mermaid
sequenceDiagram
  participant B as 瀏覽器
  participant M as main.py (FastAPI)
  participant G as graph.py (LangGraph)
  participant C as checkpoints.db
  participant L as LLM CLI (claude.exe / codex)
  participant Q as query.py (SQLite 快照)
  participant V as validate-evidence.js

  B->>M: POST /api/projects
  M-)G: 背景 thread 執行 graph.stream
  G->>C: 每個節點完成後存 checkpoint
  Note over G,C: entry_gate、skim_review、questions_review 停下等人（interrupt）
  B->>M: GET /api/projects/{id}（輪詢狀態）
  B->>M: POST /resume（Gate 確認／要不要分析／核可問題單）
  M-)G: 從 checkpoint 續跑
  G->>L: skim、classify_batch、gen_questions 呼叫 LLM
  G->>Q: gap_routing 以唯讀 SQL 查 DB 快照
  G->>V: finalize 驗證 SA-evidence.yaml
  G->>G: report 產 SA-report.md／.html
  alt 節點拋例外
    G-->>M: 記錄 error，checkpoint 停在上一個完成的節點
    B->>M: POST /retry 或在 Checkpoint 表「從這裡重跑」
    M-)G: 從該 checkpoint 重跑，同一檔案直接覆寫
  end
```

## 跨模組時序：第二輪（回填答案）

這張圖回答：第二輪為什麼不經過 LangGraph、存檔時依序改了哪些檔、什麼情況會被拒。

```mermaid
sequenceDiagram
  participant B as 回填答案頁
  participant M as main.py
  participant R as round2.py
  participant F as run 目錄檔案
  participant V as validate-evidence.js
  participant D as qdoc.py / report.py

  B->>M: PUT /api/projects/{id}/answers
  Note over M: 取 _lock，流程執行中或尚未產出問題單 → 409
  M->>R: run()
  alt v2 已發出，或答案不合規（P0／衝突延後、沒填內容）
    R-->>B: 400，不寫任何檔
  else 通過
    R->>F: 寫 SA-answers.yaml，回填 SA-evidence.yaml
    R->>V: 重跑 validator
    R->>D: 仍未解的題目產 v2；全部解完則刪掉未發出的舊 v2
    R->>F: 寫 SA-round2.yaml
    M->>F: intent 比對產生的衝突：已釐清的回寫 intent 決議紀錄，改回待問的移除
    M->>D: 重產 SA 文件
    M-->>B: validator 結果與 v2 路徑
  end
```

第二輪直接改檔，不進 LangGraph：回填是對既有 evidence 的確定性更新，不需要 LLM，也不需要 interrupt。存檔前，回填頁會列出這次的改動；已回答或延後改回仍待問的項目會標「會記為推翻答案」，確認後才送出。

## 跨模組時序：比對 intent

這張圖回答：第二輪答案怎麼和 intent 比對、LLM 的結果什麼時候才會進 evidence、什麼情況不能發 v2。

```mermaid
sequenceDiagram
  participant B as 回填答案頁
  participant M as main.py
  participant C as intent_check.py
  participant L as LLM（專案設定的 codex 或 claude）
  participant F as run 目錄檔案

  B->>M: POST /api/projects/{id}/intent-check
  Note over M: 取 _lock 組輸入；v2 已發出、沒有可比對的回覆 → 409
  M-->>B: 立即回應，比對在背景執行
  M->>L: intent 全文＋已回答／延後／已釐清的回覆＋已判定過的候選
  L-->>M: 候選（段落、intent 原文、回覆 id、不一致說明、category）
  M->>C: save()（取 _lock）
  C->>F: 丟掉無效段落與回覆 id、同段落＋同回覆不重複，寫 SA-intent-check.yaml
  C->>F: intent 複製到 run-N/source/intent/，evidence 宣告 SRC-INTENT
  B->>M: 每 3 秒 GET intent-check，直到比對結束
  B->>M: PUT intent-check（逐筆：確認是衝突／不算衝突＋理由）
  alt 不算衝突沒寫理由、候選已決定過
    M-->>B: 400，不寫任何檔
  else 通過
    C->>F: 確認的寫成 CON，must_resolve_before 由 category 查表
    M->>F: 重跑 validator、重產 SA 文件
    M-->>B: 新增的 CON，頁面重新載入，在衝突區釐清
  end
```

LLM 只產候選，候選要人逐筆確認才寫進 evidence，GATE 擋不擋仍由人決定。新增 CON 不加 `material_change_count`，evidence-schema 只把新增 UNK 和推翻既有 resolution 算進去。發 v2 前，SA-intent-check.yaml 記錄的答案 hash 必須等於目前的 SA-answers.yaml，而且候選都已決定，否則「標記已發出 v2」回 409。

## User Flow

這張圖回答：SA 在網頁上每個要做選擇的地方，選了之後會走到哪裡。

```mermaid
flowchart TD
  S([開啟 SA Agent]) --> U1{新專案?}
  U1 -->|是| N[填名稱、專案目錄、代號、LLM、來源檔]
  U1 -->|否| P[在左側選專案]
  N --> G[入口 Gate]
  G --> U2{intent 要改?}
  U2 -->|是| I[intent 維護頁逐段勾已確認後存檔；用「全部已確認」帶入的段落會標記，SA 文件摘要列出] --> G
  U2 -->|否| G2[填確認人與 DB 環境，送出]
  G2 --> U3{skim 後要分析?}
  U3 -->|否| X1([結束；之後可從 Checkpoint 表重跑])
  U3 -->|是| U4{核可問題單?}
  U4 -->|否| F[填修改意見，重新產生] --> U4
  U4 -->|是| U5{v1 要發給需求方?}
  U5 -->|是| I1[標記已發出 v1]
  U5 -->|否| A
  I1 --> A[回填答案頁填答，存檔並重新驗證]
  A --> C1[按「比對 intent」，逐筆決定候選]
  C1 --> U8{有確認是衝突的?}
  U8 -->|是| A
  U8 -->|否| U6{還有答案要補?}
  U6 -->|是| A
  U6 -->|否| U7{v2 要發出?}
  U7 -->|是，且已對目前答案比對、候選都已決定| I2[標記已發出 v2；回填頁改唯讀] --> R
  U7 -->|否| R[閱讀 SA 文件，交棒下游]
  P --> G
```

## 分析證據的條目關係（ER）

這張圖回答：`SA-evidence.yaml` 各類條目怎麼互相指，回填答案會改到哪幾類。
不是資料庫表：每個 entity 是 YAML 的一個清單，關聯靠 id 字串。結構定義以 skill 的 `references/evidence-schema.md` 為準。

```mermaid
erDiagram
  SOURCE ||--o{ FACT : "source_refs"
  SOURCE ||--o{ INFERENCE : "source_refs"
  SOURCE ||--o{ CONFLICT : "source_refs"
  SOURCE ||--o{ AS_IS_GAP : "source_refs"
  FACT |o--o| UNKNOWN : "verify_by（簡報稱現況 → DB 查證題）"
  UNKNOWN ||--o| QUESTION : "unknown_id"
  QUESTION ||--o| ANSWER : "Q-id"
  CONFLICT ||--o| ANSWER : "CON-id"
  SOURCE {
    string id PK "SRC-DOC／SRC-DB／SRC-ANS"
    string file
  }
  FACT {
    string id PK "FACT-NNN"
    string kind "requirement／current_state_claim／current_state"
    string verify_by FK
  }
  UNKNOWN {
    string id PK "UNK-NNN，回填會改"
    string priority "P0-P3"
    string resolve_by "db／human／defer"
    string status "open／resolved／deferred…"
    string resolution
  }
  QUESTION {
    string id PK "Q-NNN，SA-questions.md，不重編"
    string unknown_id FK
  }
  ANSWER {
    string key PK "Q-NNN 或 CON-NNN，SA-answers.yaml"
    string action "answered／deferred／pending"
  }
  CONFLICT {
    string id PK "CON-NNN，回填會改"
    string category
    string must_resolve_before "由 category 查表推導"
    string status
  }
  AS_IS_GAP {
    string id PK "GAP-NNN"
    string carry_to "下游必須承接"
  }
  INFERENCE {
    string id PK "INF-NNN"
    string confirmed
  }
```

回填後，被處理的 UNKNOWN 與 CONFLICT 會在 `source_refs` 加上 `SRC-ANS#Q-NNN` 或 `SRC-ANS#CON-NNN`，指回 ANSWER。

## round2.apply：回填一題

這張圖回答：一題答案存檔後，對應 unknown 的 status 最後停在哪裡、什麼情況會讓 material_change_count +1。

```mermaid
flowchart TD
  S([存檔並重新驗證]) --> I{v2 已發出?}
  I -->|是| E1([拒絕，不寫檔])
  I -->|否| C{P0 或衝突選延後，或沒填內容?}
  C -->|是| E2([拒絕，回傳錯誤])
  C -->|否| A{這題的處理方式}
  A -->|已回答，現況查證題| D1[resolution 記人工回覆；原本延後則改回 open]
  D1 --> O1([status 停在 open，留在 v2])
  A -->|已回答| R1([status := resolved，加 SRC-ANS#Q])
  A -->|延後| R2([status := deferred，加 SRC-ANS#Q])
  A -->|仍待問| P{之前已由答案處理過?}
  P -->|否| R3([不變])
  P -->|是| M{原本不是 open 且有 resolution?}
  M -->|是| MC[material_change_count +1] --> R4
  M -->|否| R4([移除 SRC-ANS#Q，status := open，resolution := null])
```

## round2.apply：回填一筆衝突

這張圖回答：衝突在回填頁能怎麼處理、什麼時候算推翻。

```mermaid
flowchart TD
  S([逐筆衝突]) --> K{must_resolve_before 非空?}
  K -->|否| X([不在回填頁處理])
  K -->|是| A{處理方式}
  A -->|已釐清| R1([status := resolved，寫 resolution，加 SRC-ANS#CON])
  A -->|仍待問| P{之前已釐清過?}
  P -->|否| R2([不變])
  P -->|是| M{原本不是 open?}
  M -->|是| MC[material_change_count +1] --> R3
  M -->|否| R3([移除 SRC-ANS#CON，status := open，resolution := null])
```

衝突不能延後：延後等於繞過 GATE，在存檔前就會被擋。

<script type="module">
import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
document.querySelectorAll("pre > code.language-mermaid").forEach(c => {
  const d = document.createElement("div");
  d.className = "mermaid";
  d.textContent = c.textContent;
  c.parentElement.replaceWith(d);
});
mermaid.initialize({ startOnLoad: true });
</script>
