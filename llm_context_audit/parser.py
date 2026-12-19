"""Tolerant parsers. This module never executes any log content."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ROLE_ALIASES = {
    "system": "system", "developer": "developer", "user": "user",
    "human": "user", "assistant": "assistant", "ai": "assistant",
    "model": "assistant", "tool": "tool", "function": "tool",
    "tool_result": "tool", "tool_output": "tool", "function_result": "tool",
    "系统": "system", "开发者": "developer", "用户": "user",
    "助手": "assistant", "工具": "tool", "工具输出": "tool",
    "工具结果": "tool", "unknown": "unknown",
}
CALL_TYPES = {"tool_call", "tool_calls", "tool_use", "function_call",
              "tool_call_request", "function_call_request", "tool_invocation", "tool_start", "on_tool_start"}
RESULT_TYPES = {"tool_result", "tool_output", "function_call_output",
                "function_result", "tool_response", "tool_call_result",
                "tool_call_output", "function_output", "execution_result", "tool_end", "on_tool_end"}
CALL_KEYS = ("tool_calls", "function_call", "tool_call", "tool_use")
RESULT_KEYS = ("tool_output", "tool_result", "tool_response", "function_call_output")
ID_KEYS = ("id", "tool_call_id", "call_id", "tool_use_id", "type", "role",
           "timestamp", "created", "name", "status", "index")
MISSING = object()


@dataclass
class Entry:
    line: int
    role: str
    kind: str
    text: str
    name: str = ""


@dataclass
class Parsed:
    entries: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    format: str = ""
    bad_lines: int = 0


def role_of(value):
    return ROLE_ALIASES.get(str(value).strip().lower(), "unknown")


def type_of(record):
    value = record.get("type") or record.get("event") or record.get("event_type") or ""
    return str(value).strip().lower().replace("-", "_").replace(" ", "_")


def as_text(value):
    if value is None or value is MISSING:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def first(record, keys):
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    return MISSING


def add(out, line, role, kind, value, name=""):
    content = as_text(value)
    if content.strip():
        out.entries.append(Entry(line, role, kind, content, as_text(name)))


def call_payload(record):
    if not isinstance(record, dict):
        return record
    # Include tool name and actual arguments; not event IDs/tracing metadata.
    obj = record.get("function")
    if not isinstance(obj, dict):
        obj = record
    name = first(obj, ("name", "tool_name", "recipient", "tool"))
    args = first(obj, ("arguments", "input", "parameters", "args"))
    if args is MISSING and isinstance(obj.get("data"), dict):
        args = first(obj["data"], ("arguments", "input", "parameters", "args"))
    if name is MISSING and args is MISSING:
        return {k: v for k, v in record.items() if k not in ID_KEYS}
    payload = {}
    if name is not MISSING:
        payload["name"] = name
    if args is not MISSING:
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (ValueError, RecursionError):
                pass
        payload["arguments"] = args
    return payload


def call_name(record):
    if not isinstance(record, dict):
        return ""
    obj = record.get("function")
    if not isinstance(obj, dict):
        obj = record
    return as_text(obj.get("name") or obj.get("tool_name") or obj.get("tool") or "")


def add_call(out, line, val):
    for call in val if isinstance(val, list) else [val]:
        add(out, line, "assistant", "tool_call", call_payload(call), call_name(call))


def add_result(out, line, val, name=""):
    if isinstance(val, list):
        # Preserve a structured array as one logical output. Otherwise
        # hundreds of short rows would evade the per-output size budget.
        text_types = {"text", "output_text", "input_text"}
        media_types = {"image", "image_url", "input_image", "audio", "input_audio", "file"}
        if val and all(isinstance(b, dict) and type_of(b) in text_types | media_types for b in val):
            parts = []
            for block in val:
                t = type_of(block)
                if t in text_types:
                    parts.append(as_text(block.get("text", "")))
                else:
                    out.warnings.append({"line": line, "message": "工具结果包含非文本媒体块；仅计占位符。"})
                    parts.append(f"[non-text media: {t}]")
            val = "\n".join(parts)
    add(out, line, "tool", "tool_output", val, name)


def content_blocks(out, line, role, content, name=""):
    blocks = content if isinstance(content, list) else [content]
    for item in blocks:
        if isinstance(item, dict):
            t = type_of(item)
            if t in CALL_TYPES:
                add_call(out, line, item)
                continue
            if t in RESULT_TYPES:
                val = first(item, ("content", "output", "result", "text", "response", "data"))
                if val is MISSING:
                    val = {k: v for k, v in item.items() if k not in ID_KEYS}
                add_result(out, line, val, item.get("name", name))
                continue
            if t in {"text", "input_text", "output_text"} or (not t and "text" in item):
                item = item.get("text", "")
            elif t in {"image", "image_url", "input_image", "audio", "input_audio", "file"}:
                # Raw base64/media is not comparable to billed text tokens.
                out.warnings.append({"line": line, "message": "发现非文本媒体块；仅计占位符，不计原始图像/音频/附件费用。"})
                item = "[non-text media: {}]".format(t)
        add(out, line, role, "tool_output" if role == "tool" else "message", item, name)


def parse_record(record, line, out, depth=0):
    if depth > 50:
        out.warnings.append({"line": line, "message": "嵌套超过 50 层，忽略该分支。"})
        return
    if isinstance(record, list):
        for part in record:
            parse_record(part, line, out, depth + 1)
        return
    if not isinstance(record, dict):
        add(out, line, "unknown", "message", record)
        return

    t = type_of(record)
    raw_role = record.get("role") or record.get("speaker") or record.get("author") or ""
    if isinstance(raw_role, dict):
        raw_role = raw_role.get("role") or raw_role.get("name") or ""
    role = role_of(raw_role)
    name = record.get("name") or record.get("tool_name") or ""

    # Explicit event type takes priority over generic 'content' or 'message'.
    if t in CALL_TYPES:
        val = first(record, ("tool_calls", "tool_call", "function_call"))
        add_call(out, line, record if val is MISSING else val)
        return
    if t in RESULT_TYPES or role == "tool":
        val = first(record, ("content", "output", "result", "tool_output", "tool_result", "response", "text", "message", "data"))
        if val is MISSING:
            val = {k: v for k, v in record.items() if k not in ID_KEYS}
        elif isinstance(val, dict) and t in {"on_tool_end", "tool_end"}:
            extracted = first(val, ("output", "result", "content"))
            if extracted is not MISSING:
                val = extracted
        add_result(out, line, val, name)
        return
    # Common wrapped events, message arrays and API response choices.
    if role == "unknown" and isinstance(record.get("output"), list) and (
            t == "response" or record.get("object") == "response"):
        for item in record["output"]:
            parse_record(item, line, out, depth + 1)
        return
    for key in ("messages", "conversation", "choices"):
        if isinstance(record.get(key), list) and role == "unknown":
            for item in record[key]:
                parse_record(item, line, out, depth + 1)
            return
    for key in ("message", "data", "payload", "delta"):
        nested = record.get(key)
        if role == "unknown" and isinstance(nested, dict) and (
                any(k in nested for k in ("role", "speaker", "author", "type", "messages",
                                          "content", "tool_calls", "tool_output"))):
            parse_record(nested, line, out, depth + 1)
            return
    if role == "unknown" and t in ROLE_ALIASES:
        role = role_of(t)

    content = first(record, ("content", "text", "message", "prompt"))
    before = len(out.entries)
    if content is not MISSING:
        content_blocks(out, line, role, content, name)
    content_kinds = {e.kind for e in out.entries[before:]}
    # Mirror aliases are read once; rich content blocks take precedence.
    val = first(record, CALL_KEYS)
    if val is not MISSING and "tool_call" not in content_kinds:
        add_call(out, line, val)
    val = first(record, RESULT_KEYS)
    if val is not MISSING and "tool_output" not in content_kinds:
        add_result(out, line, val, name)
    if before == len(out.entries) and content is MISSING and val is MISSING:
        payload = first(record, ("output", "result", "response", "input"))
        if payload is not MISSING:
            add(out, line, role, "message", payload, name)
        elif not any(k in record for k in (*CALL_KEYS, *RESULT_KEYS)):
            # Ignore usage-only/metadata-only event lines rather than estimating
            # the JSON envelope as conversation content.
            out.warnings.append({"line": line, "message": "未找到可识别的会话内容，已忽略该记录。"})


def reject_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def parse_jsonl(text, out):
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        before_entries, before_warnings = len(out.entries), len(out.warnings)
        try:
            record = json.loads(line, parse_constant=reject_constant)
            parse_record(record, number, out)
        except (ValueError, RecursionError, TypeError):
            # A partially parsed malformed line must not be counted twice.
            del out.entries[before_entries:]
            del out.warnings[before_warnings:]
            out.bad_lines += 1
            out.warnings.append({"line": number, "message": "无效 JSONL 或不可解析记录；以 unknown 原文计入估算。"})
            add(out, number, "unknown", "message", line)


# Match role headers only, not a substring within normal prose or a fenced block.
ROLE_PATTERN = "|".join(re.escape(k) for k in sorted(ROLE_ALIASES, key=len, reverse=True))
MARKER = re.compile(
    r"^\s{0,3}(?:(?P<header>#{1,6})\s+)?(?:\*\*|__)?\s*(?P<role>"
    + ROLE_PATTERN + r"|tool call|tool_call|tool output|tool result|工具调用|工具响应)\s*(?:\*\*|__)?"
    r"\s*(?:(?:\[(?P<n1>[^\]]+)\]|\((?P<n2>[^)]+)\))\s*)?"
    r"(?:(?:[:：])\s*(?:\*\*|__)?\s*(?P<body>.*)|\s*(?P<only>))$",
    re.IGNORECASE,
)
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def parse_markdown(text, out):
    active_role, active_kind, active_name = "unknown", "message", ""
    start, lines, fence = 1, [], None

    def flush():
        add(out, start, active_role, active_kind, "\n".join(lines), active_name)

    for number, line in enumerate(text.splitlines(), 1):
        match_fence = FENCE.match(line)
        if fence:
            lines.append(line)
            if (match_fence and match_fence.group(1)[0] == fence[0]
                    and len(match_fence.group(1)) >= len(fence)
                    and not line[match_fence.end():].strip()):
                fence = None
            continue
        if match_fence:
            fence = match_fence.group(1)
            lines.append(line)
            continue
        match = MARKER.match(line)
        if match and (match.group("header") or match.group("body") is not None):
            flush()
            marker = match.group("role").lower()
            active_role = role_of(marker)
            active_kind = "message"
            if marker in {"tool call", "tool_call", "工具调用"}:
                active_role, active_kind = "assistant", "tool_call"
            elif active_role == "tool" or marker in {"tool output", "tool result", "工具响应"}:
                active_role, active_kind = "tool", "tool_output"
            active_name = match.group("n1") or match.group("n2") or ""
            start = number
            lines = [match.group("body")] if match.group("body") else []
        else:
            lines.append(line)
    flush()


def parse_text(text, fmt="auto", suffix=""):
    if fmt == "auto":
        ext = suffix.lower()
        if ext in {".jsonl", ".ndjson"}:
            fmt = "jsonl"
        elif ext in {".md", ".markdown"}:
            fmt = "markdown"
        elif ext == ".txt":
            fmt = "text"
        else:
            nonempty = next((line.strip() for line in text.splitlines() if line.strip()), "")
            fmt = "jsonl" if nonempty.startswith(("{", "[")) else "text"
    out = Parsed(format=fmt)
    if fmt == "jsonl":
        parse_jsonl(text, out)
    else:
        parse_markdown(text, out)
    return out


def parse_file(path, fmt="auto"):
    path = Path(path)
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
        invalid = False
    except UnicodeDecodeError:
        text = raw.decode("utf-8-sig", errors="replace")
        invalid = True
    out = parse_text(text, fmt, path.suffix)
    if invalid:
        out.warnings.insert(0, {"line": None, "message": "非 UTF-8 字节已替换为 U+FFFD，估算可能不准。"})
    return out
