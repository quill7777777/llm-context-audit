"""Safe, completely offline JSON/HTML report writers."""
import html
import json
import os
import tempfile
from pathlib import Path


def esc(value):
    return html.escape(str(value), quote=True)


def number(value):
    return f"{value:,}"


def money(value):
    return f"{value:,.12f}".rstrip("0").rstrip(".") or "0"


def table(headers, rows):
    return (
        '<div class="table-wrap"><table><thead><tr>'
        + "".join(f"<th scope=\"col\">{esc(x)}</th>" for x in headers)
        + "</tr></thead><tbody>"
        + ("".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in row) + "</tr>" for row in rows)
           if rows else f'<tr><td colspan="{len(headers)}">暂无记录</td></tr>')
        + "</tbody></table></div>"
    )


def bar(label, val, total, percentage):
    # Width derived only from finite numeric counters (not log text).
    width = max(0.0, min(100.0, percentage))
    return (
        '<div class="bar-row"><div class="bar-label">'
        f'<span>{esc(label)}</span><span>{number(val)} · {percentage:.2f}%</span>'
        '</div><div class="track"><div class="fill" '
        f'style="width:{width:.2f}%"></div></div></div>'
    )


CSS = """
:root{color-scheme:light dark;--bg:#f3f6fa;--surface:#fff;--ink:#142137;--muted:#496079;
--line:#dce4ee;--accent:#0b786c;--soft:#e7f5f1;--track:#e8eef4;--warn:#9a4a13}
@media(prefers-color-scheme:dark){:root{--bg:#101823;--surface:#192536;--ink:#ecf4ff;
--muted:#b3c3d6;--line:#36465a;--accent:#5ed3bd;--soft:#1e403d;--track:#35465a;--warn:#ffc398}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.65 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans SC",sans-serif}
header,main,footer{max-width:1200px;margin:auto;padding:24px 28px}
header{padding-top:42px;padding-bottom:10px}h1,h2,h3,p{margin:0 0 10px}
h1{font-size:clamp(26px,4vw,42px);line-height:1.25;letter-spacing:-.035em}
h2{font-size:22px;line-height:1.4}h3{font-size:15px}a{color:var(--accent)}
small,.muted{color:var(--muted)}.source{overflow-wrap:anywhere}
nav{display:flex;flex-wrap:wrap;gap:14px;padding-top:12px}
nav a{text-decoration:none;border-bottom:1px solid var(--line)}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:20px}
.metric,section{background:var(--surface);border:1px solid var(--line);border-radius:13px;padding:20px}
.metric{min-width:0}.metric span{display:block;color:var(--muted);font-size:13px}
.metric strong{display:block;font-size:clamp(22px,3vw,31px);font-variant-numeric:tabular-nums;line-height:1.35;
word-break:break-word;margin:8px 0}.metric.emphasis{background:var(--soft)}
section{margin:0 0 18px;scroll-margin-top:12px}.two{display:grid;grid-template-columns:1fr 1fr;gap:24px}
.bar-row{margin:12px 0}.bar-label{display:flex;justify-content:space-between;gap:12px;color:var(--muted)}
.track{background:var(--track);height:8px;border-radius:5px;overflow:hidden}
.fill{background:var(--accent);height:100%;border-radius:5px}
.table-wrap{overflow:auto;margin:12px 0 2px}table{border-collapse:collapse;width:100%;text-align:left;font-size:13px}
th{color:var(--muted);background:var(--bg);font-weight:600;white-space:nowrap}th,td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}td{overflow-wrap:anywhere;max-width:380px}td:first-child{font-weight:600}
dl{display:grid;grid-template-columns:minmax(120px,180px) 1fr;gap:9px 16px;margin:10px 0}
dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}
.notice{color:var(--warn);border-left:3px solid var(--warn);padding:4px 12px;margin:10px 0}
footer{color:var(--muted);font-size:12px;padding-top:0}.num{font-variant-numeric:tabular-nums}
@media(max-width:800px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.two{grid-template-columns:1fr}
header,main,footer{padding-left:14px;padding-right:14px}section{padding:16px}}
@media(max-width:420px){.grid{grid-template-columns:1fr}dl{grid-template-columns:1fr}}
@media print{body{background:#fff;color:#000}section,.metric{break-inside:avoid}nav{display:none}}
"""


def render_html(report):
    s = report["summary"]
    co = report["cost"]
    a = report["assumptions"]
    ctx = report["context_scenario"]
    currency = esc(co["currency"])

    def metric(label, value, detail, highlight=False):
        return (
            f'<div class="metric {"emphasis" if highlight else ""}">'
            f'<span>{esc(label)}</span><strong>{esc(value)}</strong><small>{esc(detail)}</small></div>'
        )

    metrics = "".join([
        metric("日志估算 token", number(s["estimated_tokens"]), f"{s['entries']} 个分析条目"),
        metric("工具输出占比", f"{s['tool_output_pct']:.2f}%", f"{number(s['tool_output_tokens'])} token"),
        metric("重复内容占比", f"{s['repeated_pct']:.2f}%", f"{number(s['repeated_tokens'])} token"),
        metric("一次回放潜在节省", number(s["estimated_saved_tokens"]), f"{s['estimated_saving_pct']:.2f}% · 需满足前提", True),
    ])
    roles = "".join(bar(r, v["tokens"], s["estimated_tokens"], v["pct"]) for r, v in report["by_role"].items())
    kinds = "".join(bar(k, v["tokens"], s["estimated_tokens"], v["pct"]) for k, v in report["by_kind"].items())
    prices = table(["口径", "Token", f"金额 ({co['currency']})"], [
        ("单次扫描 · 输入", number(co["single_pass_input_tokens"]), money(co["single_pass_input_cost"])),
        ("单次扫描 · 输出", number(co["single_pass_output_tokens"]), money(co["single_pass_output_cost"])),
        ("单次扫描成本代理", number(s["estimated_tokens"]), money(co["single_pass_estimated_cost"])),
        ("整份日志回放 · 压缩前", number(s["estimated_tokens"]), money(co["replay_input_cost_before"])),
        ("整份日志回放 · 压缩后", number(s["estimated_remaining_tokens"]), money(co["replay_input_cost_after"])),
        ("回放潜在节省", number(s["estimated_saved_tokens"]), money(co["replay_estimated_saving"])),
    ])
    find_names = {"duplicate": "精确重复", "large_tool_output": "长工具输出", "long_message": "长消息（人工审查）"}
    finding_rows = []
    for f in report["findings"]:
        evidence = f"条目 #{f['entry_id']} / 日志第 {f['line']} 行"
        if f["type"] == "duplicate":
            if f.get("segment"):
                evidence += f" / 条目内第 {f['segment']} 行"
            evidence += f"；首次 #{f['first_entry_id']} / 日志第 {f['first_line']} 行"
            if f.get("first_segment"):
                evidence += f" / 条目内第 {f['first_segment']} 行"
        finding_rows.append([find_names.get(f["type"], f["type"]), evidence,
                             number(f["tokens"]), number(f["estimated_saved_tokens"]),
                             f["recommendation"]])
    findings = table(["类型", "证据定位", "原始 token", "增量节省", "建议"], finding_rows)
    detail = table(["条目", "日志行", "角色", "种类", "工具", "估算 token", "重复节省", "工具节省", "剩余"],
                   [[e["entry_id"], e["line"], e["role"], e["kind"], e["tool_name"] or "—",
                     number(e["estimated_tokens"]), number(e["duplicate_savings"]),
                     number(e["tool_savings"]), number(e["estimated_remaining_tokens"])] for e in report["entries"]])
    warnings = table(["行", "说明"], [[w["line"] if w["line"] is not None else "全局", w["message"]] for w in report["warnings"]])
    config = table(["配置", "值"], list(a["config"].items()))
    explanations = "".join(f"<dt>{esc(label)}</dt><dd>{esc(a[key])}</dd>" for key, label in [
        ("tokenizer", "Token 估算"), ("cost_model", "成本模型"), ("duplicate_model", "重复判定"),
        ("tool_model", "工具压缩"), ("limitations", "限制")])
    if ctx["configured_window_tokens"]:
        context = (f'<p>假设整份日志同时回放，配置窗口 {number(ctx["configured_window_tokens"])} token：'
                   f'压缩前 {ctx["full_log_replay_window_pct"]:.2f}% → 压缩后 {ctx["compressed_replay_window_pct"]:.2f}%。</p>')
    else:
        context = ""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>LLM 成本与上下文分析报告</title><style>{CSS}</style></head>
<body><header><p class="muted">LLM Context Audit · 离线估算</p><h1>成本与上下文分析报告</h1>
<p class="source">来源：{esc(report["source"])} · {esc(report["format"])} · {s["warning_count"]} 条解析/口径提示</p>
<nav><a href="#distribution">分布</a><a href="#cost">成本</a><a href="#findings">压缩建议</a><a href="#entries">明细</a><a href="#warnings">提示</a><a href="#assumptions">估算口径</a></nav></header>
<main><div class="grid">{metrics}</div>
<section id="distribution"><h2>Token 分布</h2><div class="two"><div><h3>按角色</h3>{roles}</div><div><h3>按消息种类</h3>{kinds}</div></div>{context}</section>
<section id="cost"><h2>成本估算</h2><p class="muted">配置价格：输入 {money(co["input_price"])} / 输出 {money(co["output_price"])} {currency} / 百万 token。</p>
<p class="notice">不是实际账单。单次扫描与整份日志回放是两个独立假设，不能相加。</p>{prices}</section>
<section id="findings"><h2>压缩建议与证据</h2><p>先去重节省 {number(s["duplicate_savings"])} token，再压缩长工具输出节省 {number(s["tool_output_savings"])} token；避免重复累计。</p>
<p class="muted">从高到低按估算节省排序。短引用、摘要及过滤必须可保留任务所需信息，并可追溯原始内容；此处仅提供假设，不自动改写。</p>{findings}</section>
<section id="entries"><h2>逐条分析</h2><p class="muted">条目可能来自同一个 JSONL 行里的多个内容块；报告不复制原始消息全文。</p>{detail}</section>
<section id="warnings"><h2>解析与口径提示</h2><p>坏 JSONL 行：{s["bad_jsonl_lines"]}。坏行原文按 unknown 计入，而非丢弃。</p>{warnings}</section>
<section id="assumptions"><h2>估算口径与配置</h2><dl>{explanations}</dl>{config}</section>
</main><footer>LLM Context Audit · 报告 schema {esc(report["schema_version"])} · 仅标准库生成，无外部资源</footer></body></html>"""


def atomic_write(path, value):
    path = Path(path)
    fd, temp = tempfile.mkstemp(prefix=".audit-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            file.write(value)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def write_reports(report, directory):
    """Write each file atomically; caller ensures destination is safe."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    json_path, html_path = directory / "report.json", directory / "report.html"
    atomic_write(json_path, json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    atomic_write(html_path, render_html(report))
    return json_path, html_path
