# LLM Context Audit · LLM 成本与上下文分析工具

> 我拿它审计自己的 agent 会话日志：token 估算、重复内容、超长工具结果、能压缩多少，给出带行号证据的 HTML/JSON 报告。零依赖，不上传日志。
>
> 我在本地跑通了 33 个测试（`python -m unittest discover -s tests -v`，scholarpdf 需先 `pip install -r requirements.txt`）。觉得有用麻烦点个 Star ⭐，这是我继续做下去的动力；有问题直接开 Issue。


版本 **1.0.0** · MIT 许可证 · Python 3.9+ · 零第三方依赖 · 完全离线

本工具审计 agent / LLM 会话日志中记录的文本内容：估算 token 数量与成本代理，识别精确重复、长工具结果和需要人工审查的长消息，按证据位置给出潜在压缩方案，并生成直接可打开的静态 HTML 与机器可读 JSON。

**不需要 API Key，不调用模型、不上传日志、不执行日志内命令，也不会改写原始日志。** 报告不复制原始消息全文，但会记录源文件名、角色、工具名和行号；这些元数据也可能敏感，请在分享前检查。

## 1. 安装与快速使用

1. 解压 ZIP，进入包含本 README 的 `llm-context-audit/` 目录。
2. 确认 Python 3.9 或更高版本（本次实际验证为 Python 3.12.16）：

   ```bash
   python3 --version
   ```

3. 直接运行，无需 pip install、虚拟环境、联网或第三方包：

   ```bash
   python3 -m llm_context_audit samples/agent.jsonl --out-dir audit-report
   ```

   Windows 可把 `python3` 换为 `py -3` 或 `python`。运行时的目录须是项目根目录，或自行将它加入 PYTHONPATH。

4. 在文件管理器里双击 `audit-report/report.html`；不需要启动本地 HTTP 服务。对应的 `report.json` 可供其他程序消费。

命令会输出分析条目数、估算 token、工具输出占比、节省估算和报告路径。

查看帮助与版本：

```bash
python3 -m llm_context_audit --help
python3 -m llm_context_audit --version
```

## 2. CLI 使用示例

```bash
# JSONL；默认币种 USD，输入 $1、输出 $3 / 百万 token；假设上下文窗口为 1000
python3 -m llm_context_audit samples/agent.jsonl --out-dir example_reports/jsonl --context-window 1000

# Markdown；自定义单价，以 CNY 为价格标签，工具结果目标长度 180 token
python3 -m llm_context_audit samples/agent.md --out-dir example_reports/markdown \
  --input-price 7.5 --output-price 14 --currency CNY --tool-budget 180

# 纯文本
python3 -m llm_context_audit samples/plain.txt --out-dir example_reports/text

# 自己的日志，可显式指定格式、输出路径和压缩参数
python3 -m llm_context_audit my-log.txt --format markdown --out-dir my-audit \
  --repeat-min 40 --reference-tokens 15 --tool-budget 384 --long-message 1800

# CI：遇坏 JSONL 行时仍写报告，但退出码为 2
python3 -m llm_context_audit samples/agent.jsonl --out-dir strict-audit --strict
```

最后一个示例的退出码预期为 2，因为样本刻意含有一条坏行。默认容错模式仍为 0。

| 参数 | 默认值 | 含义 |
|---|---:|---|
| FILE | 必填 | 源日志路径 |
| `--format` | auto | auto / jsonl / markdown / text |
| `--out-dir` | audit-report | 同时生成 report.html 与 report.json |
| `--input-price` | 1.0 | 每百万输入 token 假设价格 |
| `--output-price` | 3.0 | 每百万输出 token 假设价格 |
| `--currency` | USD | 币种标签，不转换货币 |
| `--repeat-min` | 32 | 最短重复候选 token 数 |
| `--reference-tokens` | 12 | 用短引用替换一次重复的假设长度，至少 1，小于 repeat-min |
| `--tool-budget` | 256 | 每个工具输出条目的压缩后目标，至少等于 reference-tokens |
| `--long-message` | 1200 | 长非工具消息人工审查阈值 |
| `--context-window` | 0 | 启用整个日志一次回放占窗口比例，0 表示关闭 |
| `--strict` | 关闭 | 发现坏 JSONL 行时，写报告后退出 2 |

价格必须是有限非负数（上限 10^12），可配置为 0 用于只看 token。默认价格是**演示假设，不是任何模型的当前官方报价**。如需接近实际费用，请把供应商针对具体模型与计费档位的价格换算成每百万 token 后手动填写。

退出码：0 成功（允许坏行）；1 文件 I/O、覆盖保护等运行错误；2 参数错误或 strict 模式检测到坏 JSONL 行。可以重复运行，报告目录中同名报告会被替换，但不允许输出覆盖源日志。每个报告文件以临时文件原子替换，两个文件不是事务式同时提交。

## 3. 输入格式与容错

### JSONL / NDJSON

每个物理行一个 JSON 对象或数组；支持常见消息、嵌套消息、消息数组及 API 风格事件：

```jsonl
{"role":"system","content":"你是数据助手。"}
{"role":"user","content":"查询样本。"}
{"role":"assistant","tool_calls":[{"id":"c1","function":{"name":"read","arguments":"{\"file\":\"sample.txt\"}"}}]}
{"role":"tool","name":"read","tool_call_id":"c1","content":"工具结果"}
{"type":"function_call","name":"lookup","arguments":{"q":"x"}}
{"type":"function_call_output","output":"结果"}
{"message":{"role":"assistant","content":"完成。"}}
{"role":"assistant","content":[{"type":"text","text":"读取"},{"type":"tool_use","name":"read","input":{"file":"x"}}]}
{"role":"user","content":[{"type":"tool_result","tool_use_id":"c1","content":"结果"}]}
```

识别范围：
- role/speaker/author（含中英文角色别名）；system、developer、user/human、assistant/ai/model、tool/function。
- content/text/message/prompt 等正文别名；message/data/payload/delta 等含可识别字段的包装；messages/conversation/choices 数组。
- tool_calls、function_call、tool_call、tool_use 及工具结果别名；event/type/event_type 的常见工具调用、结果和 on_tool_start/on_tool_end 事件。
- 内容块中的 tool_use、tool_result、text/input_text/output_text；识别出的图片/音频/附件块只写占位符，不估算二进制媒体费用。
- 同记录中镜像的内容块与工具字段优先采用内容块，避免常见重复计数。调用文本包括规范化工具名称与参数，不计入 ID/trace 元数据。工具结果的结构化数组作为一个结果条目。
- 有效 JSON 但仅含 usage/元数据等无可识别内容的记录会提示并跳过，不以 JSON 包装体计费。工具输出若找不到正文则尝试回退至剔除 ID 等元数据之后的字段。
- 坏行原文以 unknown 单独计入估算，记录实际行号，继续分析后续行；最高递归深度保护。UTF-8 BOM 支持；非法 UTF-8 字节以替换字符补齐并提示。

### Markdown / 纯文本

例如：

```markdown
## System
你是数据助手。

**User:** 请查询样本。
## Assistant
读取原始记录。

### Tool call [read]
{"file":"sample.txt"}

### Tool output [read]
工具结果内容

助手：任务完成。
```

识别独立角色标题（`## User`）、角色冒号（`User:` / `用户：`）、加粗标记、工具名可选的方括号或圆括号。角色标记行不是正文；围栏代码块（反引号或波浪号）内部的类似标记不拆消息。无角色文本归 unknown，作为输入代理计费。普通文本不会推断真实说话人。

自动格式按扩展名优先：.jsonl/.ndjson → JSONL；.md/.markdown → Markdown；.txt → text；其他扩展名检查首个非空行是否以花括号或方括号开始。格式识别有歧义时手动指定 --format。Markdown/text 共用角色解析器。

## 4. 估算与成本口径

### 4.1 Token 估算（非真实 tokenizer）

对每个分析条目的正文逐行估算：
- ASCII 字母、数字、下划线连续串，长度除以 4 后向上取整。
- 单个 ASCII 空格不另计；连续空格的额外部分每 4 字符向上取整。
- 其他 Unicode 字符按 UTF-8 字节数除以 4 向上取整，至少 1；CRLF 算 1。
- 示例：`hello world` 估算 4 token；`你好，世界` 估算 5 token。本算法为快速、可解释的经验近似，模型实际分词数可能更高或更低。

原始日志包装和聊天协议固定开销不计；工具调用中的名称和参数按紧凑 JSON 文本计，结构化数据也按规范化 JSON 计。按角色及种类汇总，工具输出占比 = 工具输出 token / 全部估算 token；空日志比例为 0。

日志可能保留完整快照、delta、重试或不同模型请求，本工具**不将它们自动重组成真实请求历史**。总 token 指记录内容的估算总量，而非真正的计费 token。

### 4.2 两种独立成本情景

设 P_in、P_out 为每百万 token 的价格：

1. **单次扫描成本代理**：把 assistant（含 tool_call）标为输出，其余角色（含 tool_output 和 unknown）标为输入。

   单次代理成本 = 输入 token × P_in / 1,000,000 + 输出 token × P_out / 1,000,000。

2. **未来一次完整日志回放情景**：过去的所有记录均视为未来请求的输入。

   回放前成本 = 全部日志 token × P_in / 1,000,000；

   回放后成本 = (全部日志 token − 潜在节省 token) × P_in / 1,000,000；

   回放节省 = 潜在节省 token × P_in / 1,000,000。

两个情景不能相加；均不是账单预测。历史 assistant 输出不会因为后续压缩而获得退款。实际累计会话费用涉及每次调用上下文重发、缓存、分词器、隐含推理、媒体、折扣等。JSON 金额最多保留 12 位小数；比例保留 2 位小数。

`--context-window` 给出假设全部内容一次回放时的估算窗口占比，而非历史请求上下文峰值；若超过窗口会提示。

### 4.3 重复与压缩建议

1. **精确重复**：统一换行并去首尾空白（注意代码缩进语义），用 SHA-256 比较内容，不区分角色；先匹配整条，再对未整条命中的条目匹配达到阈值的长行。同一个条目整体重复时，不再把其子行算一遍。保存第一次出现的条目与行号。
2. **短引用节省**：若消费者可访问首次出现的正文或外部原始库存储，则每次重复假设替换为 reference-tokens 长度；原始重复 token 与可节省 token 分别列出。
3. **长工具结果**：先扣除该条目的重复节省，再对剩余结果超过 tool-budget 的部分计算增量节省，建议字段裁剪、分页、过滤、检索和可追溯摘要。预算只是目标，不代表实际压缩器能无损做到。
4. **长非工具消息**：阈值命中后提供人工审查建议，不擅自设定压缩比例，不计入量化节省。保留系统规则、必要的用户约束及关键证据。

总节省 = 重复节省 + 工具输出增量节省。每条的剩余量不小于 0，总估算 token = 总剩余 + 总节省。

重复检测是**精确内容检测**，不是语义相似度或自动摘要。跨角色相同文本也不一定冗余，例如用户重申要求，务必检查。第一次出现的完整工具结果也可能被提议压缩，因此必须把原始全文保留在外部可访问的位置，否则短引用不能保证可恢复。压缩建议的潜在效果未执行模型调用验证，不代表真实质量或费用收益。

## 5. 报告说明

HTML 无脚本、无字体/CDN 等外部资源，直接浏览本地文件即可。包含：

- 四个核心指标：估算 token、工具输出占比、重复内容占比、潜在一次回放节省；
- 角色及消息种类分布、可选窗口使用率；
- 两种成本情景、价格参数；
- 按增量节省排序的发现：类型、源日志行号、首次出现位置、token 及建议；
- 逐条分析、解析警告、完整估算假设。

JSON schema 版本 1.0，主要字段：

| 字段 | 内容 |
|---|---|
| source / format | 输入来源和识别格式 |
| assumptions | 估算模型说明与全部配置 |
| summary | 总量、工具输出占比、重复量、重复和工具压缩增量、坏行数 |
| by_role / by_kind | 角色与消息种类的汇总及占比 |
| cost | 输入/输出价格、单次成本代理、一次回放成本与节省 |
| context_scenario | 可选窗口使用率 |
| findings | 证据定位与建议，estimated_saved_tokens 是增量节省 |
| entries | 条目 ID、日志行、角色、种类、工具名、估算量和剩余量 |
| warnings | 解析及估算口径提示 |

JSONL 同一物理行可生成多个分析条目；Markdown 条目 line 指角色标记所在行。无角色前导内容从第一行开始。segment/first_segment 为解析后条目内部的 1-based 行号，不一定对应原始文件的绝对行。条目 ID 可唯一定位报告明细。

## 6. 样本与自动化测试

`samples/` 是完全合成的演示数据，不涉及真实订单或用户资料。有意包含重复说明、重复工具调用、长工具输出及 JSONL 损坏行。

运行：

```bash
python3 -m unittest discover -s tests -v
```

预期为所有测试通过。覆盖角色与事件解析、嵌套结构、富内容/结构化结果、坏行与编码、代码围栏、重复与预算去重、价格计算、空日志、HTML 转义与 JSON/HTML 文件、CLI 参数/严格模式和源文件保护。

交付内置三组运行生成的报告：

| 样本 | 估算 token | 工具输出占比 | 假设节省 token | 潜在节省成本 |
|---|---:|---:|---:|---:|
| agent.jsonl（默认价格，窗口 1000） | 2,108 | 83.40% | 1,583 (75.09%) | 0.001583 USD |
| agent.md（CNY 自定义价格，目标 180） | 1,940 | 90.62% | 1,566 (80.72%) | 0.011745 CNY |
| plain.txt（默认价格） | 322 | 40.68% | 65 (20.19%) | 0.000065 USD |

具体测试命令、结果及额外检查见 TEST_REPORT.md。合成数据有意展示极端重复，以上节省率不能外推到真实业务。

## 7. 已知限制与使用建议

- 只支持 UTF-8 文本与逐行 JSON，非多行美化 JSON 文件、数据库、压缩包或二进制日志；可先导出/转换。未知字段、框架自定义事件可能需要增加 parser.py 中的适配逻辑。
- 不读取 provider usage 计费字段来替换估算，也不按实际请求或模型分组；日志中有完整请求快照/流式 delta 时可能重复累计。对话分支、并发和缓存计费未重建。
- 不提供模型特定 tokenizer 或误差保证；在混合语言、长数字、代码、emoji、特殊 Unicode、非文本媒体上误差可能较大。
- 精确重复会漏掉改写、语义重复、多行片段（非整条且单行低于阈值）、分散工具结果。跨角色匹配及首尾空白忽略也可能出现业务上的误判。
- 候选压缩目标只提供数字假设；不会发送摘要给模型，也不自动执行压缩。请以任务准确性、可追溯性、安全边界为优先。
- 整个日志读入内存，并保留条目和报告数据；超大日志建议先按会话切分。不要把多个不相关会话直接当成单次请求。
- HTML 转义不可信字段且不包含活动脚本，但报告文件可含源路径、工具名等敏感元数据；请按日志数据分类保管。
- 仅在 Python 3.12.16 的实际执行环境中运行验证；源码使用 Python 3.9+ 标准库接口，未逐一实测所有 Python 版本/操作系统。

## 8. 文件结构

```text
llm-context-audit/
├── README.md
├── LICENSE
├── TEST_REPORT.md
├── llm_context_audit/
│   ├── __init__.py
│   ├── __main__.py
│   ├── parser.py
│   ├── analyzer.py
│   └── report.py
├── samples/
│   ├── agent.jsonl
│   ├── agent.md
│   └── plain.txt
├── tests/
│   └── test_audit.py
└── example_reports/
    ├── jsonl/        (report.html, report.json)
    ├── markdown/     (report.html, report.json)
    └── text/         (report.html, report.json)
```

可扩展入口：parser.py 添加框架适配；analyzer.py 修改 token 估算或压缩规则；report.py 扩展报告视图。遵循现有 JSON schema 或升级版本，并运行测试。
