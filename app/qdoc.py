"""問題單對外版本：md＋html（取代 gen-questions-docx.js 產的 docx）。
gen-questions-docx.js 會擋的三件事改在 check() 用程式檢查：Q-id 重複、不可逆題有建議預設、對外欄位含技術物件名。"""
import html
from datetime import date
from pathlib import Path

from . import rules

PRIORITY_NOTE = {"P0": "不答就不能動工，答錯不可逆", "P1": "動工前要答", "P2": "可延後"}


def check(questions: list[dict]) -> list[str]:
    errors = []
    ids = [q["id"] for q in questions]
    errors += [f"Q-id 重複：{i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for q in questions:
        if q.get("reversibility") == "hard" and (q.get("recommended_default") or q.get("default_reason")):
            errors.append(f"{q['id']}：不可逆題不得有建議預設")
        if (leaks := rules.tech_leaks(q)):
            errors.append(f"{q['id']}：對外欄位含技術物件名 {', '.join(leaks)}")
    return errors


def _title(project: str, round_: int) -> str:
    return f"{project} 需求確認問題單 v{round_}"


def render_md(questions: list[dict], round_: int, project: str) -> str:
    out = [f"# {_title(project, round_)}", "",
           f"產出日期：{date.today().isoformat()}　共 {len(questions)} 題，"
           f"P0 {sum(q.get('priority') == 'P0' for q in questions)} 題", ""]
    for q in questions:
        out += [f"## {q['id']}［{q.get('priority', '')}］{q['question']}", ""]
        out.append(f"- 為什麼要問：{q.get('why_it_matters_business', '')}")
        if q.get("owner"):
            out.append(f"- 請誰回答：{q['owner']}")
        if q.get("options"):
            out.append("- 選項：")
            out += [f"  - {k}. {v}" for k, v in q["options"].items()]
        if q.get("recommended_default"):
            out.append(f"- 建議預設：{q['recommended_default']}（{q.get('default_reason') or ''}）")
        out += ["- 回答：", ""]
    return "\n".join(out)


def render_html(questions: list[dict], round_: int, project: str) -> str:
    e = html.escape
    items = []
    for q in questions:
        pri = q.get("priority", "")
        opts = "".join(f"<li><b>{e(k)}.</b> {e(v)}</li>" for k, v in (q.get("options") or {}).items())
        default = (f"<p class='def'>建議預設：{e(q['recommended_default'])}（{e(q.get('default_reason') or '')}）</p>"
                   if q.get("recommended_default") else "")
        items.append(f"""<article class="q {e(pri.lower())}">
  <h2><span class="id">{e(q['id'])}</span><span class="pri" title="{e(PRIORITY_NOTE.get(pri, ''))}">{e(pri)}</span>{e(q['question'])}</h2>
  <p class="why">為什麼要問：{e(q.get('why_it_matters_business', ''))}</p>
  {f"<p class='who'>請誰回答：{e(q['owner'])}</p>" if q.get('owner') else ''}
  {f"<ol class='opts'>{opts}</ol>" if opts else ''}
  {default}
  <div class="ans">回答：</div>
</article>""")
    p0 = sum(q.get("priority") == "P0" for q in questions)
    return f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(_title(project, round_))}</title>
<style>
  :root {{ --fg:#212529; --muted:#6c757d; --line:rgba(90,130,20,.22); --accent:#84C100; --ink:#4f7a0f; --p0:#c62828; --p0-soft:#fdecea; }}
  body {{ margin:0; padding:24px 16px 48px; font:14px/1.7 "Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif; color:var(--fg); background:#fff; }}
  main {{ max-width:860px; margin:0 auto; }}
  header {{ border-bottom:3px solid var(--accent); padding-bottom:8px; margin-bottom:16px; }}
  h1 {{ font-size:20px; margin:0; }}
  .meta {{ color:var(--muted); font-size:12.5px; }}
  .legend {{ color:var(--muted); font-size:12.5px; margin:0 0 16px; }}
  .q {{ border:1px solid var(--line); border-radius:8px; padding:12px 16px; margin-bottom:12px; break-inside:avoid; }}
  .q.p0 {{ border-color:var(--p0); }}
  .q h2 {{ font-size:15px; margin:0 0 6px; display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; }}
  .id {{ font-family:Consolas,monospace; color:var(--muted); font-size:13px; }}
  .pri {{ font-size:12px; padding:0 8px; border-radius:999px; background:#eef6dc; color:var(--ink); }}
  .p0 .pri {{ background:var(--p0-soft); color:var(--p0); }}
  .why, .who, .def {{ margin:2px 0; color:var(--muted); }}
  .opts {{ margin:6px 0; padding-left:1.4em; list-style:none; }}
  .ans {{ margin-top:8px; min-height:3.2em; border-top:1px dashed var(--line); padding-top:6px; color:var(--muted); }}
  @media print {{ body {{ padding:0; }} .q {{ border-color:#999; }} }}
</style></head>
<body><main>
<header><h1>{e(_title(project, round_))}</h1>
<div class="meta">產出日期：{date.today().isoformat()}　共 {len(questions)} 題，P0 {p0} 題</div></header>
<p class="legend">P0＝{PRIORITY_NOTE['P0']}；P1＝{PRIORITY_NOTE['P1']}；P2＝{PRIORITY_NOTE['P2']}。請在每題「回答」處填寫。</p>
{''.join(items)}
</main></body></html>
"""


def _name(round_: int) -> str:
    return f"SA-questions_v{round_}"


def is_issued(run_dir, round_: int) -> bool:
    """issued/ 有這一版就是已發出。規則同 gen-questions-docx.js：issued/ 的版本任何情況都不得覆蓋。"""
    d = Path(run_dir) / "issued"
    return any((d / f"{_name(round_)}{ext}").exists() for ext in (".md", ".html"))


def issue(run_dir, round_: int) -> list[str]:
    """把 SA-questions_v<輪次>.md／.html 複製到 issued/，之後這一版不能重產。回傳複製到的路徑。"""
    if is_issued(run_dir, round_):
        raise ValueError(f"v{round_} 已標記為已發出")
    src = [Path(run_dir) / f"{_name(round_)}{ext}" for ext in (".md", ".html")]
    src = [p for p in src if p.exists()]
    if not src:
        raise ValueError(f"v{round_} 問題單還沒產生")
    d = Path(run_dir) / "issued"
    d.mkdir(exist_ok=True)
    out = []
    for p in src:
        (d / p.name).write_bytes(p.read_bytes())
        out.append(str(d / p.name))
    return out


def write(questions: list[dict], round_: int, project: str, run_dir) -> dict:
    """寫 SA-questions_v<輪次>.md／.html；檢查不過或這一版已發出就不寫，回傳錯誤。
    還沒發出的版本可以重產覆蓋（例如核可後發現錯字），等同 docx 腳本的 --force。"""
    if is_issued(run_dir, round_):
        return {"code": 1, "output": f"v{round_} 已發出（issued/ 有存檔），不得覆蓋；要修正只能進下一輪或下一個 run",
                "md": None, "html": None}
    errors = check(questions)
    if errors:
        return {"code": 1, "output": "\n".join(errors), "md": None, "html": None}
    base = Path(run_dir) / _name(round_)
    md, page = base.with_suffix(".md"), base.with_suffix(".html")
    md.write_text(render_md(questions, round_, project), encoding="utf-8")
    page.write_text(render_html(questions, round_, project), encoding="utf-8")
    return {"code": 0, "output": f"{len(questions)} 題", "md": str(md), "html": str(page)}
