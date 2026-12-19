"""Command line: python -m llm_context_audit FILE [options]."""
import argparse
import sys
from pathlib import Path

from . import __version__
from .analyzer import Config, analyze
from .parser import parse_file
from .report import write_reports


def build_parser():
    p = argparse.ArgumentParser(description="离线 LLM 成本与上下文分析；仅 Python 标准库。")
    p.add_argument("file", type=Path, help="JSONL、Markdown 或纯文本日志")
    p.add_argument("--format", choices=["auto", "jsonl", "markdown", "text"], default="auto",
                   help="输入格式（默认按扩展名/内容判断）")
    p.add_argument("--out-dir", type=Path, default=Path("audit-report"), help="报告目录，写入 report.json 与 report.html")
    p.add_argument("--input-price", type=float, default=1.0, help="每百万输入 token 单价（假设值 1.0）")
    p.add_argument("--output-price", type=float, default=3.0, help="每百万输出 token 单价（假设值 3.0）")
    p.add_argument("--currency", default="USD", help="价格币种标签，默认 USD，不做汇率换算")
    p.add_argument("--repeat-min", type=int, default=32, help="最小重复候选 token 数，默认 32")
    p.add_argument("--reference-tokens", type=int, default=12, help="短引用估算长度，默认 12")
    p.add_argument("--tool-budget", type=int, default=256, help="工具结果压缩目标 token / 条目，默认 256")
    p.add_argument("--long-message", type=int, default=1200, help="长非工具消息人工审查阈值，默认 1200")
    p.add_argument("--context-window", type=int, default=0, help="可选整份日志回放窗口（0=关闭）")
    p.add_argument("--strict", action="store_true", help="坏 JSONL 行仍生成报告，但退出码为 2")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv=None):
    p = build_parser()
    args = p.parse_args(argv)
    try:
        config = Config(input_price=args.input_price, output_price=args.output_price,
                        currency=args.currency, repeat_min=args.repeat_min,
                        reference_tokens=args.reference_tokens, tool_budget=args.tool_budget,
                        long_message=args.long_message, context_window=args.context_window)
    except ValueError as e:
        p.error(str(e))
    try:
        source = args.file.resolve()
        for filename in ("report.json", "report.html"):
            if (args.out_dir / filename).resolve() == source:
                raise ValueError("报告目标与源日志相同，拒绝覆盖输入")
        parsed = parse_file(args.file, args.format)
        report = analyze(parsed, config, source=str(args.file))
        j, h = write_reports(report, args.out_dir)
    except (OSError, ValueError, RecursionError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    s, cost = report["summary"], report["cost"]
    print(f"完成：{s['entries']} 条目 | 估算 {s['estimated_tokens']} token | 工具输出 {s['tool_output_pct']:.2f}%")
    print(f"假设一次回放可节省 {s['estimated_saved_tokens']} token ({s['estimated_saving_pct']:.2f}%)"
          f"，约 {cost['replay_estimated_saving']:.12g} {cost['currency']}")
    print(f"坏 JSONL 行：{s['bad_jsonl_lines']}；提示：{s['warning_count']}")
    print(f"JSON: {j}\nHTML: {h}")
    return 2 if args.strict and s["bad_jsonl_lines"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
