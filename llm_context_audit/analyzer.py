"""Explainable token estimation and non-overlapping replay savings."""
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass


TOKEN_RE = re.compile(r"[A-Za-z0-9_]+| +|\r\n|\s|[^\s]", re.UNICODE)
ROLES = ("system", "developer", "user", "assistant", "tool", "unknown")
KINDS = ("message", "tool_call", "tool_output")


def estimate_tokens(text):
    """Language-independent heuristic, not a provider tokenizer."""
    total = 0
    for match in TOKEN_RE.finditer(text):
        s = match.group()
        if s[0] == " ":
            total += math.ceil((len(s) - 1) / 4)
        elif s[0].isascii() and (s[0].isalnum() or s[0] == "_"):
            total += math.ceil(len(s) / 4)
        elif s[0] == "\r" and s == "\r\n":
            total += 1
        else:
            # Each CJK character, symbol, line break, emoji, etc. gets at
            # least one token (longer UTF-8 code points may be more expensive).
            total += max(1, math.ceil(len(s.encode("utf-8", errors="replace")) / 4))
    return total


def blocks(text):
    """Split into individual lines, retaining every character."""
    return text.splitlines(keepends=True) or [text]


def signature(text):
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8", errors="surrogatepass")).hexdigest()


@dataclass(frozen=True)
class Config:
    input_price: float = 1.0
    output_price: float = 3.0
    currency: str = "USD"
    repeat_min: int = 32
    reference_tokens: int = 12
    tool_budget: int = 256
    long_message: int = 1200
    context_window: int = 0

    def __post_init__(self):
        for name in ("input_price", "output_price"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1e12:
                raise ValueError(f"{name} 必须为 [0, 10^12] 内有限非负数")
        if not self.currency.strip():
            raise ValueError("currency 不能为空")
        for name in ("reference_tokens", "tool_budget", "repeat_min", "long_message", "context_window"):
            value = getattr(self, name)
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} 必须为非负整数")
        if self.reference_tokens < 1 or self.repeat_min <= self.reference_tokens:
            raise ValueError("repeat_min 必须大于 reference_tokens，reference_tokens 至少为 1")
        if self.tool_budget < self.reference_tokens:
            raise ValueError("tool_budget 不能小于 reference_tokens")
        if self.long_message < 1:
            raise ValueError("long_message 至少为 1")


def pct(part, total):
    return round(100 * part / total, 2) if total else 0.0


def amount(tokens, price):
    return round(tokens / 1_000_000 * price, 12)


def analyze(parsed, config=None, source=""):
    c = config or Config()
    by_role = Counter({r: 0 for r in ROLES})
    by_kind = Counter({k: 0 for k in KINDS})
    counts_by_role = Counter({r: 0 for r in ROLES})
    seen_full, seen_lines = {}, {}
    rows, findings = [], []
    repeated_tokens = repeat_saved = tool_saved = 0

    def duplicate(entry_id, line, segment, tokens, first, scope):
        return {
            "type": "duplicate", "entry_id": entry_id, "line": line,
            "segment": segment, "scope": scope, "tokens": tokens,
            "first_entry_id": first[0], "first_line": first[1],
            "first_segment": first[2], "estimated_saved_tokens": max(0, tokens-c.reference_tokens),
            "recommendation": "保留首份完整内容；若消费者可访问首份/外部索引，将后续副本改为短引用。先审查角色和语义。",
        }

    for entry_id, entry in enumerate(parsed.entries, 1):
        parts = blocks(entry.text)
        part_sizes = [estimate_tokens(part) for part in parts]
        n = sum(part_sizes)
        by_role[entry.role] += n
        counts_by_role[entry.role] += 1
        by_kind[entry.kind] += n
        entry_repeat = 0
        entry_duplicate_tokens = 0
        key = signature(entry.text)
        # Whole-entry matching first; fall back to repeated long lines. A
        # duplicate full entry is not also counted as duplicate lines.
        if n >= c.repeat_min and key in seen_full:
            found = duplicate(entry_id, entry.line, None, n, seen_full[key], "entry")
            findings.append(found)
            entry_repeat += found["estimated_saved_tokens"]
            entry_duplicate_tokens += n
        else:
            for index, (part, size) in enumerate(zip(parts, part_sizes), 1):
                if size < c.repeat_min:
                    continue
                line_key = signature(part)
                first = seen_lines.get(line_key)
                if first:
                    found = duplicate(entry_id, entry.line, index, size, first, "line_in_entry")
                    findings.append(found)
                    entry_repeat += found["estimated_saved_tokens"]
                    entry_duplicate_tokens += size
                else:
                    seen_lines[line_key] = (entry_id, entry.line, index)
        if n >= c.repeat_min:
            seen_full.setdefault(key, (entry_id, entry.line, None))
        repeated_tokens += entry_duplicate_tokens
        repeat_saved += entry_repeat

        entry_tool = 0
        remaining = n - entry_repeat
        if entry.kind == "tool_output" and remaining > c.tool_budget:
            entry_tool = remaining - c.tool_budget
            tool_saved += entry_tool
            findings.append({
                "type": "large_tool_output", "entry_id": entry_id, "line": entry.line,
                "tokens": n, "after_duplicate_tokens": remaining,
                "target_tokens": c.tool_budget, "estimated_saved_tokens": entry_tool,
                "recommendation": "使用字段白名单、分页、过滤、截断或有损摘要；保留原始结果供按需追溯，验证目标长度与任务完整性。",
            })
        elif entry.kind != "tool_output" and remaining >= c.long_message:
            findings.append({
                "type": "long_message", "entry_id": entry_id, "line": entry.line,
                "tokens": n, "estimated_saved_tokens": 0,
                "recommendation": "审查长消息、历史摘要或检索式加载的可行性；系统规则、用户约束及必要代码不可直接删除。此项未量化。",
            })

        rows.append({
            "entry_id": entry_id, "line": entry.line, "role": entry.role,
            "kind": entry.kind,
            "tool_name": entry.name.encode("utf-8", errors="replace").decode("utf-8"),
            "estimated_tokens": n, "duplicate_tokens": entry_duplicate_tokens,
            "duplicate_savings": entry_repeat, "tool_savings": entry_tool,
            "estimated_saved_tokens": entry_repeat + entry_tool,
            "estimated_remaining_tokens": n - entry_repeat - entry_tool,
        })

    total = sum(by_role.values())
    saved = repeat_saved + tool_saved
    remaining = total - saved
    # Single pass proxy prices logged assistant/tool-call content as output,
    # everything else (incl. unknown) as input. Real billing depends on
    # per-request history, cache, provider tokenizer, multimodal etc.
    output = by_role["assistant"]
    input_ = total - output
    baseline = amount(input_, c.input_price) + amount(output, c.output_price)
    known_tool = by_kind["tool_output"]
    warnings = list(parsed.warnings)
    if not rows:
        warnings.append({"line": None, "message": "没有可分析的非空内容。"})
    if by_role["unknown"]:
        warnings.append({"line": None, "message": "unknown 内容在单次扫描成本代理中暂按输入计价；其真实角色未知。"})
    if c.context_window and total > c.context_window:
        warnings.append({"line": None, "message": "假如整份日志同时回放，估算长度超过配置的上下文窗口；不是历史峰值检测。"})
    findings.sort(key=lambda x: (-x["estimated_saved_tokens"], x["entry_id"], x.get("segment") or 0))

    report = {
        "schema_version": "1.0",
        "source": str(source).encode("utf-8", errors="replace").decode("utf-8"),
        "format": parsed.format,
        "assumptions": {
            "tokenizer": "启发式估算：ASCII 字母/数字/下划线连续串每 4 字符向上取整，单空格不另计，连续空格的额外部分每 4 个向上取整，其他 Unicode 字符按 UTF-8 字节数/4 向上取整（至少 1）；无消息封装与模型专用分词开销。",
            "cost_model": "非供应商报价：一次扫描代理将 assistant（含工具调用）按输出、其他角色（含 unknown 和工具结果）按输入计价；整份日志回放一次的节省均按输入价格计算。两个情景不可相加。",
            "duplicate_model": "忽略首尾空白并统一 CRLF/CR；整条精确匹配优先，否则检测条目内长行的精确匹配，跨角色；保留首次出现，后续每个候选按固定短引用长度估算。不是语义重复。",
            "tool_model": "在扣除重复节省之后，对每个 tool_output 条目将剩余长度压至配置预算，节省仅在能达到预算且不丢必要信息时成立。不会自动改写日志。",
            "limitations": "不含真实 tokenizer、聊天封装、缓存折扣、隐含推理、多模态价格、并发、每轮累计重发或税费；快照/流式事件未重组，若日志记录同一内容多次将重复统计。整段日志可能远大于一次请求。",
            "config": vars(c),
        },
        "summary": {
            "entries": len(rows), "estimated_tokens": total,
            "bad_jsonl_lines": parsed.bad_lines, "warning_count": len(warnings),
            "tool_output_tokens": known_tool, "tool_output_pct": pct(known_tool, total),
            "tool_call_tokens": by_kind["tool_call"],
            "repeated_tokens": repeated_tokens, "repeated_pct": pct(repeated_tokens, total),
            "duplicate_savings": repeat_saved, "tool_output_savings": tool_saved,
            "estimated_saved_tokens": saved, "estimated_saving_pct": pct(saved, total),
            "estimated_remaining_tokens": remaining,
        },
        "by_role": {r: {"entries": counts_by_role[r], "tokens": by_role[r], "pct": pct(by_role[r], total)} for r in ROLES},
        "by_kind": {k: {"tokens": by_kind[k], "pct": pct(by_kind[k], total)} for k in KINDS},
        "cost": {
            "currency": c.currency, "unit": "per 1,000,000 tokens",
            "input_price": c.input_price, "output_price": c.output_price,
            "single_pass_input_tokens": input_, "single_pass_output_tokens": output,
            "single_pass_input_cost": amount(input_, c.input_price),
            "single_pass_output_cost": amount(output, c.output_price),
            "single_pass_estimated_cost": round(baseline, 12),
            "replay_input_cost_before": amount(total, c.input_price),
            "replay_input_cost_after": amount(remaining, c.input_price),
            "replay_estimated_saving": amount(saved, c.input_price),
        },
        "context_scenario": {
            "configured_window_tokens": c.context_window or None,
            "full_log_replay_window_pct": pct(total, c.context_window) if c.context_window else None,
            "compressed_replay_window_pct": pct(remaining, c.context_window) if c.context_window else None,
        },
        "findings": findings, "entries": rows, "warnings": warnings,
    }
    return report
