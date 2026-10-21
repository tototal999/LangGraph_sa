"""SA 文件：給人讀的分析報告（md＋html），全部由 SA-evidence.yaml、SA-questions.md、intent 組出來，不呼叫 LLM。
是工作文件，evidence 變了就重產，不走「已發出」保護。"""
import html
import re
from datetime import date
from pathlib import Path
from typing import Optional

import yaml

from . import intent as intent_md

KIND = {"requirement": "需求", "current_state_claim": "簡報稱現況（待查證）", "current_state": "現況（DB 已查證）"}
STATUS = {"open": "未解", "resolved": "已解決", "assumed": "採預設", "deferred": "延後", "obsolete": "作廢"}
_FACT_ID = re.compile(r"FACT-\d{3,}")


def _questions(attempt_dir: Path) -> list[dict]:
    p = attempt_dir / "SA-questions.md"
    if not p.exists():
        return []
    return yaml.safe_load(p.read_text(encoding="utf-8").split("```yaml", 1)[1].split("```", 1)[0]) or []


def _ref(r: str) -> str:
    """SRC-DOC#檔名#p-001 → 檔名 p-001；其餘原樣。"""
    parts = r.split("#")
    if parts[0] == "SRC-INTENT" and len(parts) > 1:
        return f"intent「{parts[1]}」"
    return " ".join(parts[1:]) if parts[0] in ("SRC-DOC", "SRC-PPT") and len(parts) > 1 else r


def build(evidence: dict, questions: list[dict], intent: Optional[intent_md.IntentForm], validator: dict,
          project: str) -> list[dict]:
    """回傳章節清單；每章 {title, note, text, rows, items}。md 與 html 都從這份資料產生。"""
    ev = evidence
    facts, unknowns = ev.get("facts", []), ev.get("unknowns", [])
    conflicts, gaps, infs = ev.get("conflicts", []), ev.get("as_is_gaps", []), ev.get("inferences", [])
    q_of = {q.get("unknown_id"): q for q in questions}
    prov = ev.get("provenance", {})
    passed = validator.get("code") == 0
    # 已解決衝突點名的 FACT：只標「涉及裁決」。點名不代表被推翻（衝突兩邊的 FACT 都會被點名），要看裁決內容
    overruled = {}
    for c in conflicts:
        if c.get("status") == "resolved":
            for fid in _FACT_ID.findall(c.get("description", "")):
                overruled.setdefault(fid, []).append(c["id"])

    def count(items, status):
        return sum(1 for i in items if i.get("status") == status)

    secs = [{"title": "摘要", "rows": [
        ("專案", project),
        ("來源", "、".join(Path(s["file"]).name for s in ev.get("sources", []) if s.get("file"))),
        ("輪次", f"run {prov.get('run', 1)}／attempt {prov.get('attempt', 1)}／round {prov.get('round', 1)}"),
        ("出關判定", f"{'GATE PASS，可進下一階段' if passed else 'GATE BLOCKED，尚不能進下一階段'}（validator exit {validator.get('code')}）"),
        ("條目", f"需求與現況 {len(facts)}、未知 {len(unknowns)}（已解決 {count(unknowns, 'resolved')}、未解 {count(unknowns, 'open')}、"
                 f"延後 {count(unknowns, 'deferred')}）、衝突 {len(conflicts)}、現況落差 {len(gaps)}、推論 {len(infs)}"),
        ("產出日期", date.today().isoformat()),
    ]}]
    if intent:
        bulk = [n for n, s in intent.sections.items() if s.bulk] + ([intent_md.Q_SECTION] if intent.questions_bulk else [])
        secs[0]["rows"].append(("intent 確認方式", f"以「全部已確認」帶入、未逐段勾選：{'、'.join(bulk)}" if bulk
                                else "已確認的段落都逐段勾選"))

    if intent:
        s = intent.sections
        secs.append({"title": "問題與期望結果", "text": [("問題", s["問題"].text), ("誰受影響", s["誰受影響"].text),
                                                    ("期望結果", s["期望結果"].text)]})
        secs.append({"title": "範圍與約束", "text": [("約束", s["約束"].text)]})
    else:
        secs.append({"title": "問題與期望結果", "note": "找不到 intent 檔，本章省略。"})

    secs.append({"title": "需求與現況", "items": [{
        "id": f["id"], "head": f["statement"],
        "lines": [("類型", KIND.get(f.get("kind"), f.get("kind", "")))]
                 + ([("涉及裁決", f"出現在已裁決的 {'、'.join(overruled[f['id']])}，是否仍適用以「衝突與裁決」的裁決內容為準")] if f["id"] in overruled else []),
        "refs": f.get("source_refs", []), "flag": f["id"] in overruled} for f in facts]})

    def answered(u):
        q = q_of.get(u["id"])
        lines = [("答案", u.get("resolution") or "")]
        if u.get("status") == "assumed":
            lines.append(("風險承擔人", u.get("risk_owner") or ""))
        return {"id": u["id"], "head": (q or {}).get("question") or u.get("question", ""),
                "lines": [("優先級", u.get("priority", ""))] + lines, "refs": u.get("source_refs", []),
                "tag": (q or {}).get("id")}

    done = [answered(u) for u in unknowns if u.get("status") in ("resolved", "assumed")]
    done += [{"id": i["id"], "head": i.get("statement", ""),
              "lines": [("類型", "推論，已確認"), ("理由", i.get("rationale", ""))], "refs": i.get("source_refs", [])}
             for i in infs if i.get("confirmed")]
    secs.append({"title": "已定案事項", "items": done, "note": None if done else "沒有已解決的未知或已確認的推論。"})

    secs.append({"title": "衝突與裁決", "items": [{
        "id": c["id"], "head": c.get("description", ""),
        "lines": [("狀態", STATUS.get(c.get("status"), c.get("status", ""))), ("裁決", c.get("resolution") or "（尚未裁決）"),
                  ("須在此前解決", "、".join(c.get("must_resolve_before") or []) or "—")],
        "refs": c.get("source_refs", [])} for c in conflicts], "note": None if conflicts else "來源之間沒有發現矛盾。"})

    secs.append({"title": "現況落差", "items": [{
        "id": g["id"], "head": g.get("requirement", ""),
        "lines": [("現況", g.get("current_state", "")), ("交給", "、".join(g.get("carry_to") or []))],
        "refs": g.get("source_refs", [])} for g in gaps],
        "note": "現況落差不擋出關，但下游必須依「交給」承接，不能在交棒時漏掉。" if gaps else "沒有現況落差。"})

    pending = []
    for u in unknowns:
        if u.get("status") == "open":
            q = q_of.get(u["id"])
            lines = [("優先級", u.get("priority", "")), ("狀態", "未解" + ("（現況查證題，只能由 DB 查證結案）" if u.get("resolve_by") == "db" else ""))]
            if u.get("resolution"):
                lines.append(("目前回覆", u["resolution"]))
            pending.append({"id": u["id"], "head": (q or {}).get("question") or u.get("question", ""), "lines": lines,
                            "refs": u.get("source_refs", []), "tag": (q or {}).get("id")})
        elif u.get("status") == "deferred":
            pending.append({"id": u["id"], "head": u.get("question", ""),
                            "lines": [("優先級", u.get("priority", "")), ("狀態", "延後"), ("說明", u.get("resolution") or "")],
                            "refs": u.get("source_refs", [])})
    for i in infs:
        if not i.get("confirmed"):
            pending.append({"id": i["id"], "head": i.get("statement", ""),
                            "lines": [("狀態", "推論，未確認，不得當成需求"), ("理由", i.get("rationale", "")),
                                      ("猜錯的影響", i.get("impact_if_wrong", ""))], "refs": i.get("source_refs", [])})
    secs.append({"title": "未決與延後", "items": pending, "note": None if pending else "沒有未決項目。"})

    if passed:
        nxt = ["先做 SA/impact：以本文件的已定案事項為準，找出會動到的系統物件與相依（EBS 物件用 ebs-brownfield）。",
               "再交 /spec 寫 SD-spec.md（不放在 docs/sa/）：只能沿用已解決、或採預設且有具名風險承擔人的項目；"
               "來源保留 SRC-ANS#Q-xxx 與 SRC-DB#；現況落差依「交給」帶進下游。",
               "標「涉及裁決」的需求，寫規格前先對照「衝突與裁決」，被裁決排除的內容不得寫進規格。"]
    else:
        nxt = ["回到 SA Agent 處理未解的 P0 與衝突（回填答案頁），重新驗證到 GATE PASS 後再交棒。",
               "問不到答案的 P0 另開查證（spike）。"]
    secs.append({"title": "下一步", "steps": nxt})
    return secs


def render_md(secs: list[dict], title: str) -> str:
    out = [f"# {title}", ""]
    for n, s in enumerate(secs, 1):
        out += [f"## {n}. {s['title']}", ""]
        if s.get("note"):
            out += [s["note"], ""]
        for k, v in s.get("rows", []):
            out.append(f"- **{k}**：{v}")
        if s.get("rows"):
            out.append("")
        for label, text in s.get("text", []):
            out += [f"### {label}", "", text or "（空白）", ""]
        for it in s.get("items", []):
            tag = f"（{it['tag']}）" if it.get("tag") else ""
            flag = "⚠ " if it.get("flag") else ""
            out.append(f"- {flag}**{it['id']}**{tag} {it['head']}")
            out += [f"  - {k}：{v}" for k, v in it["lines"] if v]
            if it.get("refs"):
                out.append(f"  - 來源：{'、'.join(_ref(r) for r in it['refs'])}")
        if s.get("items"):
            out.append("")
        out += [f"{i}. {t}" for i, t in enumerate(s.get("steps", []), 1)]
        if s.get("steps"):
            out.append("")
    return "\n".join(out)


def render_html(secs: list[dict], title: str) -> str:
    e = html.escape
    toc, body = [], []
    for n, s in enumerate(secs, 1):
        toc.append(f'<li><a href="#s{n}">{n}. {e(s["title"])}</a></li>')
        h = [f'<section id="s{n}"><h2>{n}. {e(s["title"])}</h2>']
        if s.get("note"):
            h.append(f'<p class="note">{e(s["note"])}</p>')
        if s.get("rows"):
            h.append("<dl>" + "".join(f"<dt>{e(k)}</dt><dd>{e(str(v))}</dd>" for k, v in s["rows"]) + "</dl>")
        for label, text in s.get("text", []):
            paras = "".join(f"<p>{e(ln.lstrip('> ').strip())}</p>" for ln in (text or "（空白）").splitlines() if ln.strip())
            h.append(f"<h3>{e(label)}</h3>{paras}")
        for it in s.get("items", []):
            tag = f'<span class="tag">{e(it["tag"])}</span>' if it.get("tag") else ""
            lines = "".join(f"<li><b>{e(k)}</b>　{e(str(v))}</li>" for k, v in it["lines"] if v)
            refs = f'<li class="refs">來源：{e("、".join(_ref(r) for r in it["refs"]))}</li>' if it.get("refs") else ""
            h.append(f'<article class="item{" flag" if it.get("flag") else ""}"><div class="head"><span class="id">{e(it["id"])}</span>{tag}'
                     f'<span class="txt">{e(it["head"])}</span></div><ul>{lines}{refs}</ul></article>')
        if s.get("steps"):
            h.append("<ol>" + "".join(f"<li>{e(t)}</li>" for t in s["steps"]) + "</ol>")
        body.append("".join(h) + "</section>")
    return f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<style>
  :root {{ --fg:#212529; --muted:#6c757d; --line:rgba(90,130,20,.22); --accent:#84C100; --ink:#4f7a0f; --soft:#eef6dc; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font:14px/1.7 "Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif; color:var(--fg); background:#fff; }}
  .wrap {{ display:grid; grid-template-columns:220px minmax(0,1fr); gap:24px; max-width:1100px; margin:0 auto; padding:24px 16px 48px; }}
  nav {{ position:sticky; top:16px; align-self:start; font-size:13px; }}
  nav ol {{ list-style:none; padding:0; margin:0; }}
  nav a {{ display:block; padding:4px 8px; color:var(--ink); text-decoration:none; border-radius:6px; }}
  nav a:hover {{ background:var(--soft); }}
  header {{ grid-column:1 / -1; border-bottom:3px solid var(--accent); padding-bottom:8px; }}
  h1 {{ font-size:20px; margin:0; }}
  h2 {{ font-size:16px; margin:24px 0 8px; padding-bottom:4px; border-bottom:1px solid var(--line); }}
  h3 {{ font-size:14px; margin:12px 0 4px; color:var(--ink); }}
  p {{ margin:2px 0; }}
  .note {{ color:var(--muted); }}
  dl {{ display:grid; grid-template-columns:max-content 1fr; gap:4px 16px; margin:0; }}
  dt {{ color:var(--muted); }} dd {{ margin:0; }}
  .item {{ border:1px solid var(--line); border-radius:8px; padding:8px 12px; margin-bottom:8px; break-inside:avoid; }}
  .item .head {{ display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; font-weight:500; }}
  .id, .tag {{ font-family:Consolas,monospace; font-size:12.5px; color:var(--muted); }}
  .tag {{ background:var(--soft); color:var(--ink); padding:0 6px; border-radius:999px; }}
  .item ul {{ list-style:none; margin:4px 0 0; padding:0; color:#444; }}
  .item b {{ font-weight:500; color:var(--muted); }}
  .refs {{ font-size:12.5px; color:var(--muted); }}
  .flag {{ border-color:#e0a800; background:#fffbea; }}
  @media (max-width:720px) {{ .wrap {{ grid-template-columns:1fr; }} nav {{ position:static; }} }}
  @media print {{ nav {{ display:none; }} .wrap {{ grid-template-columns:1fr; }} }}
</style></head>
<body><div class="wrap">
<header><h1>{e(title)}</h1></header>
<nav><ol>{''.join(toc)}</ol></nav>
<main>{''.join(body)}</main>
</div></body></html>
"""


def write(run_dir, attempt_dir, project: str, intent_path: Optional[Path], validator: dict) -> dict:
    """寫 SA-report.md／.html 到 run 目錄。"""
    attempt_dir, run_dir = Path(attempt_dir), Path(run_dir)
    evidence = yaml.safe_load((attempt_dir / "SA-evidence.yaml").read_text(encoding="utf-8")) or {}
    form = intent_md.parse(intent_path.read_text(encoding="utf-8")) if intent_path and intent_path.exists() else None
    secs = build(evidence, _questions(attempt_dir), form, validator, project)
    title = f"{project} 系統分析文件（SA）"
    md, page = run_dir / "SA-report.md", run_dir / "SA-report.html"
    md.write_text(render_md(secs, title), encoding="utf-8")
    page.write_text(render_html(secs, title), encoding="utf-8")
    return {"code": 0, "md": str(md), "html": str(page)}
