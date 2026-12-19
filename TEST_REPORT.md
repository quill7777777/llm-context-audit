# 实测与交付验证记录

版本 1.0.0；执行日期 2026-12-20；Python 3.12.16；Linux；仅 Python 标准库。样本全部为合成数据。

## 1. 自动化测试

在项目根目录真实执行：

```sh
python3 -m unittest discover -s tests -v
```

结果：**33 个测试全部通过，0 失败 / 0 错误，退出码 0**。其中包括：

- 12+ 项日志解析、角色/工具事件、坏行、UTF-8、结构化工具输出等验证；
- 精确重复、短引用预算、长工具输出、价格及计数守恒的断言；
- JSON 回读与 HTML 内容转义、代码围栏和无原文复制；
- 三种样本的 CLI 子进程、参数校验、strict 坏行行为、输出源文件覆盖保护。

完整 unittest 实际输出如下（耗时随机器变化）：

```text
test_context_window (test_audit.AnalysisTests.test_context_window) ... ok
test_cost_and_tool_ratio (test_audit.AnalysisTests.test_cost_and_tool_ratio) ... ok
test_empty_log (test_audit.AnalysisTests.test_empty_log) ... ok
test_estimation_known_values (test_audit.AnalysisTests.test_estimation_known_values) ... ok
test_full_duplicates_not_double_counted (test_audit.AnalysisTests.test_full_duplicates_not_double_counted) ... ok
test_long_message_not_quantified (test_audit.AnalysisTests.test_long_message_not_quantified) ... ok
test_long_repeated_line (test_audit.AnalysisTests.test_long_repeated_line) ... ok
test_short_repeat_ignored (test_audit.AnalysisTests.test_short_repeat_ignored) ... ok
test_tool_incremental_savings_and_invariants (test_audit.AnalysisTests.test_tool_incremental_savings_and_invariants) ... ok
test_zero_prices_and_invalid_configs (test_audit.AnalysisTests.test_zero_prices_and_invalid_configs) ... ok
test_cli_custom_prices (test_audit.IntegrationTests.test_cli_custom_prices) ... ok
test_cli_samples (test_audit.IntegrationTests.test_cli_samples) ... ok
test_invalid_cli_prices_and_missing_file (test_audit.IntegrationTests.test_invalid_cli_prices_and_missing_file) ... ok
test_refuse_source_overwrite (test_audit.IntegrationTests.test_refuse_source_overwrite) ... ok
test_strict_bad_lines (test_audit.IntegrationTests.test_strict_bad_lines) ... ok
test_anthropic_mixed (test_audit.ParseTests.test_anthropic_mixed) ... ok
test_auto_formats (test_audit.ParseTests.test_auto_formats) ... ok
test_bad_lines_continued (test_audit.ParseTests.test_bad_lines_continued) ... ok
test_events (test_audit.ParseTests.test_events) ... ok
test_jsonl_unicode_separator_and_crlf (test_audit.ParseTests.test_jsonl_unicode_separator_and_crlf) ... ok
test_markdown_fences_and_markers (test_audit.ParseTests.test_markdown_fences_and_markers) ... ok
test_mirror_fields (test_audit.ParseTests.test_mirror_fields) ... ok
test_multimedia_placeholder (test_audit.ParseTests.test_multimedia_placeholder) ... ok
test_openai_calls (test_audit.ParseTests.test_openai_calls) ... ok
test_plain_no_marker (test_audit.ParseTests.test_plain_no_marker) ... ok
test_rich_tool_result_media (test_audit.ParseTests.test_rich_tool_result_media) ... ok
test_roles (test_audit.ParseTests.test_roles) ... ok
test_structured_tool_array_single_output (test_audit.ParseTests.test_structured_tool_array_single_output) ... ok
test_usage_only_no_tokens (test_audit.ParseTests.test_usage_only_no_tokens) ... ok
test_utf8_bom_and_bad_byte (test_audit.ParseTests.test_utf8_bom_and_bad_byte) ... ok
test_wrapped_arrays_and_choices (test_audit.ParseTests.test_wrapped_arrays_and_choices) ... ok
test_escape_and_no_message_content (test_audit.ReportTests.test_escape_and_no_message_content) ... ok
test_json_html_files (test_audit.ReportTests.test_json_html_files) ... ok

----------------------------------------------------------------------
Ran 33 tests in 0.622s

OK
```

## 2. 三种格式实际运行

执行命令：

```sh
python3 -m llm_context_audit samples/agent.jsonl --out-dir example_reports/jsonl --context-window 1000
python3 -m llm_context_audit samples/agent.md --out-dir example_reports/markdown --input-price 7.5 --output-price 14 --currency CNY --tool-budget 180
python3 -m llm_context_audit samples/plain.txt --out-dir example_reports/text
```

以上命令均正常退出（0）；生成 3 份 JSON 与 3 份 HTML。实际终端摘要：

```text
完成：13 条目 | 估算 2108 token | 工具输出 83.40%
假设一次回放可节省 1583 token (75.09%)，约 0.001583 USD
坏 JSONL 行：1；提示：4

完成：10 条目 | 估算 1940 token | 工具输出 90.62%
假设一次回放可节省 1566 token (80.72%)，约 0.011745 CNY
坏 JSONL 行：0；提示：1

完成：6 条目 | 估算 322 token | 工具输出 40.68%
假设一次回放可节省 65 token (20.19%)，约 6.5e-05 USD
坏 JSONL 行：0；提示：1
```

再独立执行回读检查：

| 样本 | Token 总量 | 重复节省 | 长工具结果增量节省 | 剩余 | 计数守恒 |
|---|---:|---:|---:|---:|---|
| JSONL | 2108 | 960 | 623 | 525 | PASS |
| Markdown | 1940 | 867 | 699 | 374 | PASS |
| 纯文本 | 322 | 65 | 0 | 257 | PASS |

三份报告均验证了：逐条总 token 相加等于总计，逐条节省相加等于发现列表节省之和，且总 token = 节省 + 剩余。

单独运行 strict 模式，确认退出码 **2**（因为故意加入 1 条坏 JSONL 行），同时 JSON/HTML 报告存在且非空。

## 3. HTML 静态检查

真实使用标准库 HTMLParser 加载三份实际生成的 HTML，验证：
- 文档包含分布、成本、发现、逐条明细、警告、假设等六个 section。
- 页内导航的所有目标存在。
- 不存在 script、iframe、object，也无外部 href 或 src。
- 对输入中恶意 HTML 标记进行实体转义，测试中的私密消息正文不会直接进入报告。

三份报告检查全部通过。另尝试用环境的 Chromium launcher 打开本地文件，发现运行环境缺少 /usr/lib/chromium/chromium 二进制，实际浏览器启动失败；因此明确**没有进行真实浏览器截图/渲染验收**。HTML 文件是完整的静态文档，已通过上述生成和结构检查，可在用户本机浏览器直接打开。

## 4. 验证边界

- 没有对真实模型 tokenizer 或供应商账单进行精度校准，默认价格是示例假设。
- 自动化测试证明代码按所述口径运行，不证明任何真实压缩方案对任务准确性无影响。
- 未对全部操作系统和 Python 版本做矩阵测试。
