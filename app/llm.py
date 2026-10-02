"""LLM 呼叫層：透過本機 codex CLI（ChatGPT 訂閱登入），不用 API key。
SA 規則直接讀 skill 檔放進 prompt；輸出以 --output-schema 限定 JSON 結構。"""
import json
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from . import config

T = TypeVar("T", bound=BaseModel)

ROLE = (
    "你是本工具內的 Source Analyst，依下列 system-analysis skill 規則工作。"
    "每次只完成「本次任務」指定的單一步驟，最終回覆只輸出符合 output schema 的 JSON。"
    "不要執行任何指令、不要讀寫檔案，只根據本 prompt 與附圖作答。"
    "不得把推論寫成事實；不得替需求提出者回答；不得設計 table、API 或寫 PL/SQL。"
    "所有文字使用繁體中文，物件名保留英文。"
)


@lru_cache(maxsize=1)
def skill_text() -> str:
    parts = [(config.SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")]
    for p in sorted((config.SKILL_DIR / "references").glob("*.md")):
        parts.append(f"\n\n# ===== references/{p.name} =====\n\n" + p.read_text(encoding="utf-8"))
    return "".join(parts)


def strict_schema(model: type[BaseModel]) -> dict:
    """Pydantic schema → OpenAI strict 格式：每個 object 全欄位 required、禁止額外欄位。"""
    schema = model.model_json_schema()

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            node.pop("default", None)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


class LLMError(RuntimeError):
    pass


class CodexLLM:
    def __init__(self, model: str = config.MODEL, effort: str = config.EFFORT):
        self.model = model
        self.effort = effort

    def ask(self, step: str, user: list | str, schema: type[T]) -> T:
        blocks = [{"type": "text", "text": user}] if isinstance(user, str) else user
        text = "\n\n".join(b["text"] for b in blocks if b["type"] == "text")
        images = [b["path"] for b in blocks if b["type"] == "image_path"]
        prompt = f"{ROLE}\n\n# ===== system-analysis skill =====\n\n{skill_text()}\n\n# ===== 本次任務 =====\n\n{text}"

        config.DATA_DIR.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config.DATA_DIR) as tmp:
            schema_file = Path(tmp, "schema.json")
            out_file = Path(tmp, "out.json")
            schema_file.write_text(json.dumps(strict_schema(schema), ensure_ascii=False), encoding="utf-8")
            cmd = [
                config.CODEX_BIN, "exec", "-",
                "-m", self.model,
                "-c", f"model_reasoning_effort={self.effort}",
                "-s", "read-only",
                "-C", tmp,
                # 不載入使用者 config.toml：該設定會讓 codex 啟動時配置 1GB 失敗，且 SA 用不到外掛／MCP
                "--ignore-user-config",
                "--skip-git-repo-check", "--ephemeral", "--color", "never",
                "--output-schema", str(schema_file),
                "-o", str(out_file),
            ]
            for img in images:
                cmd += ["-i", img]
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                   timeout=config.CODEX_TIMEOUT)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise LLMError(f"{step}: codex 無法執行：{e}") from e
            if p.returncode != 0:
                raise LLMError(f"{step}: codex exit {p.returncode}：{(p.stderr or p.stdout).strip()[-800:]}")
            raw = out_file.read_text(encoding="utf-8").strip() if out_file.exists() else ""
        if not raw:
            raise LLMError(f"{step}: codex 沒有回傳內容")
        try:
            return schema.model_validate_json(raw)
        except ValidationError as e:
            raise LLMError(f"{step}: codex 輸出不符 schema：{e}") from e


class ClaudeLLM:
    """claude CLI --print；--json-schema 限定輸出，結果在 structured_output。只有附圖時開 Read 讀圖。"""

    def __init__(self, model: str = config.CLAUDE_MODEL):
        self.model = model

    def ask(self, step: str, user: list | str, schema: type[T]) -> T:
        blocks = [{"type": "text", "text": user}] if isinstance(user, str) else user
        text = "\n\n".join(b["text"] for b in blocks if b["type"] == "text")
        images = [b["path"] for b in blocks if b["type"] == "image_path"]
        prompt = f"# ===== system-analysis skill =====\n\n{skill_text()}\n\n# ===== 本次任務 =====\n\n{text}"
        role = ROLE
        tools = ["--tools", ""]
        if images:
            role += "附圖只能用 Read 工具讀下列圖檔，不讀其他任何檔案。"
            prompt += "\n\n# ===== 附圖 =====\n\n" + "\n".join(images)
            tools = ["--tools", "Read", "--add-dir", *sorted({str(Path(i).parent) for i in images})]

        config.DATA_DIR.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config.DATA_DIR) as tmp:
            cmd = [
                config.CLAUDE_BIN, "-p",
                "--model", self.model,
                "--output-format", "json",
                "--system-prompt", role,
                "--json-schema", json.dumps(strict_schema(schema), ensure_ascii=False),
                # 不載入使用者／專案設定、hooks、MCP、skills，也不留 session 檔
                "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
                "--no-session-persistence",
                *tools,
            ]
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                   cwd=tmp, timeout=config.CODEX_TIMEOUT)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise LLMError(f"{step}: claude 無法執行：{e}") from e
        try:
            out = json.loads(p.stdout)
        except json.JSONDecodeError:
            raise LLMError(f"{step}: claude exit {p.returncode}：{(p.stderr or p.stdout).strip()[-800:]}")
        if p.returncode != 0 or out.get("is_error") or out.get("structured_output") is None:
            raise LLMError(f"{step}: claude 失敗（exit {p.returncode}，{out.get('subtype')}）：{str(out.get('result'))[-800:]}")
        try:
            return schema.model_validate(out["structured_output"])
        except ValidationError as e:
            raise LLMError(f"{step}: claude 輸出不符 schema：{e}") from e
