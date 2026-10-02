"""來源檔 snapshot、抽文字、pptx 轉 PNG。"""
import hashlib
import re
import shutil
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

DOCX_PARAS_PER_PAGE = 30
XLSX_ROWS_PER_PAGE = 40


def next_run(sa_dir: Path) -> int:
    nums = [int(m.group(1)) for p in sa_dir.glob("run-*") if (m := re.fullmatch(r"run-(\d+)", p.name))]
    return (max(nums) if nums else 0) + 1


def source_ids(files: list[str]) -> list[str]:
    """pptx → SRC-PPT、xlsx → SRC-XLS、其他 → SRC-DOC；同類第二份起加序號（SRC-PPT2…）"""
    counts: dict[str, int] = {}
    ids = []
    for f in files:
        ext = f.lower().rsplit(".", 1)[-1]
        base = {"pptx": "SRC-PPT", "xlsx": "SRC-XLS"}.get(ext, "SRC-DOC")
        counts[base] = counts.get(base, 0) + 1
        ids.append(base if counts[base] == 1 else f"{base}{counts[base]}")
    return ids


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _shape_text(shape) -> list[str]:
    out = []
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for s in shape.shapes:
            out += _shape_text(s)
    if shape.has_text_frame and shape.text_frame.text.strip():
        out.append(shape.text_frame.text.strip())
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            out.append(" | ".join(c.text.strip() for c in row.cells))
    return out


def _has_picture(shape) -> bool:
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        return any(_has_picture(s) for s in shape.shapes)
    return shape.shape_type == MSO_SHAPE_TYPE.PICTURE


def pptx_pages(path: Path, src_id: str) -> list[dict]:
    pages = []
    for i, slide in enumerate(Presentation(str(path)).slides, start=1):
        texts = []
        for shape in slide.shapes:
            texts += _shape_text(shape)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            texts.append("[備註] " + slide.notes_slide.notes_text_frame.text.strip())
        pages.append({
            "ref": f"{src_id}#slide-{i:03d}",
            "src": src_id,
            "p": i,
            "text": "\n".join(texts),
            "has_picture": any(_has_picture(s) for s in slide.shapes),
            "png": None,
        })
    return pages


def docx_pages(path: Path, src_id: str) -> list[dict]:
    doc = Document(str(path))
    lines = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for t in doc.tables:
        for row in t.rows:
            lines.append(" | ".join(c.text.strip() for c in row.cells))
    return _line_pages(lines, path, src_id)


def text_pages(path: Path, src_id: str) -> list[dict]:
    """md／txt：非空行每 DOCX_PARAS_PER_PAGE 行一頁，ref 格式同 docx。先試 UTF-8，失敗改 cp950（Big5）。"""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp950", errors="replace")
    return _line_pages([ln.strip() for ln in text.splitlines() if ln.strip()], path, src_id)


def _line_pages(lines: list[str], path: Path, src_id: str) -> list[dict]:
    pages = []
    for n, start in enumerate(range(0, max(len(lines), 1), DOCX_PARAS_PER_PAGE), start=1):
        pages.append({
            "ref": f"{src_id}#{path.name}#p-{n:03d}",
            "src": src_id,
            "p": n,
            "text": "\n".join(lines[start:start + DOCX_PARAS_PER_PAGE]),
            "has_picture": False,
            "png": None,
        })
    return pages


def xlsx_pages(path: Path, src_id: str) -> list[dict]:
    """每個工作表一頁；超過 XLSX_ROWS_PER_PAGE 列再切。ref 帶工作表名。"""
    wb = load_workbook(str(path), read_only=True, data_only=True)
    pages = []
    try:
        for ws in wb.worksheets:
            rows = [" | ".join(str(c) for c in r if c is not None)
                    for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
            chunks = [rows[i:i + XLSX_ROWS_PER_PAGE] for i in range(0, max(len(rows), 1), XLSX_ROWS_PER_PAGE)]
            for n, chunk in enumerate(chunks, start=1):
                suffix = f"-{n}" if len(chunks) > 1 else ""
                pages.append({
                    "ref": f"{src_id}#{path.name}#sheet-{ws.title}{suffix}",
                    "src": src_id,
                    "p": len(pages) + 1,
                    "text": "\n".join(chunk),
                    "has_picture": False,
                    "png": None,
                })
    finally:
        wb.close()
    return pages


def render_pptx_png(pptx: Path, out_dir: Path) -> list[Path]:
    """用 PowerPoint COM 匯出每頁 PNG。"""
    import pythoncom
    import win32com.client

    out_dir.mkdir(parents=True, exist_ok=True)
    pythoncom.CoInitialize()
    app = win32com.client.DispatchEx("PowerPoint.Application")
    try:
        pres = app.Presentations.Open(str(pptx.resolve()), True, False, False)
        paths = []
        try:
            for i in range(1, pres.Slides.Count + 1):
                p = out_dir / f"slide-{i:03d}.png"
                pres.Slides(i).Export(str(p), "PNG", 1600, 900)
                paths.append(p)
        finally:
            pres.Close()
        return paths
    finally:
        app.Quit()
        pythoncom.CoUninitialize()


def snapshot(files: list[str], run_dir: Path) -> list[Path]:
    src_dir = run_dir / "source"
    src_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for f in files:
        dst = src_dir / Path(f).name
        shutil.copy2(f, dst)
        out.append(dst)
    return out


def extract_pages(path: Path, src_id: str) -> list[dict]:
    """只抽文字（不轉 PNG），供 intent 起草用；ref 與 ingest 節點一致。"""
    suffix = path.suffix.lower()
    if suffix == ".pptx":
        return pptx_pages(path, src_id)
    if suffix == ".xlsx":
        return xlsx_pages(path, src_id)
    if suffix in (".md", ".txt"):
        return text_pages(path, src_id)
    return docx_pages(path, src_id)
