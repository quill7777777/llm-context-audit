import json
import math
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from llm_context_audit.analyzer import Config, analyze, estimate_tokens
from llm_context_audit.parser import parse_file, parse_text
from llm_context_audit.report import render_html, write_reports

ROOT = Path(__file__).resolve().parents[1]


def log(*records):
    return parse_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records), "jsonl")


class ParseTests(unittest.TestCase):
    def test_roles(self):
        p = log({"role":"system","content":"rules"},{"role":"human","text":"hi"},
                {"role":"assistant","content":"yes"},{"role":"function","content":"done"})
        self.assertEqual([e.role for e in p.entries], ["system","user","assistant","tool"])
        self.assertEqual(p.entries[-1].kind, "tool_output")

    def test_openai_calls(self):
        p = log({"role":"assistant","content":"before","tool_calls":[
            {"id":"x","function":{"name":"lookup","arguments":"{\"n\":2}"}}]},
            {"role":"tool","tool_call_id":"x","content":"result","name":"lookup"})
        self.assertEqual([e.kind for e in p.entries], ["message","tool_call","tool_output"])
        self.assertEqual(p.entries[1].name, "lookup")
        self.assertEqual(json.loads(p.entries[1].text), {"name":"lookup","arguments":{"n":2}})
        self.assertNotIn('"id"', p.entries[1].text)

    def test_anthropic_mixed(self):
        p = log({"role":"assistant","content":[{"type":"text","text":"hi"},
            {"type":"tool_use","name":"search","input":{"q":"test"}}]},
            {"role":"user","content":[{"type":"text","text":"hi"},
             {"type":"tool_result","tool_use_id":"id","content":[{"type":"text","text":"abc"}]}]})
        self.assertEqual([e.role for e in p.entries], ["assistant","assistant","user","tool"])
        self.assertEqual(p.entries[-1].text, "abc")

    def test_events(self):
        p = log({"type":"function_call","name":"read","arguments":{"path":"a"}},
                {"type":"function_call_output","output":"content"},
                {"event":"tool-end","result":{"ok":True}},
                {"event":"on_tool_start","name":"read","data":{"input":{"path":"a"}}},
                {"event":"on_tool_end","name":"read","data":{"output":"done"}})
        self.assertEqual([e.kind for e in p.entries],
                         ["tool_call","tool_output","tool_output","tool_call","tool_output"])
        self.assertEqual(p.entries[-1].text,"done")
        self.assertEqual(json.loads(p.entries[-2].text)["arguments"], {"path":"a"})

    def test_wrapped_arrays_and_choices(self):
        p = log({"messages":[{"role":"system","content":"abc"},{"role":"user","content":"xyz"}]},
                {"choices":[{"message":{"role":"assistant","content":"response"}}]},
                {"data":{"role":"tool","result":"data"}},
                {"object":"response","output":[{"type":"message","role":"assistant",
                    "content":[{"type":"output_text","text":"response2"}]}]})
        self.assertEqual(len(p.entries),5)
        self.assertEqual([e.line for e in p.entries],[1,1,2,3,4])

    def test_mirror_fields(self):
        p = log({"role":"assistant","content":[{"type":"tool_use","name":"a","input":{"b":1}}],
                "tool_calls":[{"name":"a","arguments":{"b":1}}]})
        self.assertEqual(len(p.entries),1)

    def test_bad_lines_continued(self):
        p = parse_text('{"role":"user","content":"ok"}\nnot json\n\n'
                       '{"role":"assistant","content":"later"}\nNaN','jsonl')
        self.assertEqual(p.bad_lines,2)
        self.assertEqual([e.line for e in p.entries],[1,2,4,5])
        self.assertEqual(p.entries[1].role,"unknown")
        self.assertEqual(p.entries[2].text,"later")

    def test_jsonl_unicode_separator_and_crlf(self):
        p=parse_text('{"role":"user","content":"a\u2028b"}\r\n{"role":"assistant","content":"c"}','jsonl')
        self.assertEqual(p.bad_lines,0)
        self.assertEqual(len(p.entries),2)
        self.assertEqual(p.entries[0].text,"a\u2028b")

    def test_structured_tool_array_single_output(self):
        p=log({"role":"tool","content":[{"n":i,"value":"样本数据"} for i in range(100)]})
        self.assertEqual(len(p.entries),1)
        r=analyze(p,Config(tool_budget=100))
        self.assertGreater(r["summary"]["tool_output_savings"],0)

    def test_rich_tool_result_media(self):
        p=log({"role":"tool","content":[{"type":"text","text":"result"},
               {"type":"image","data":"secret"}]})
        self.assertEqual(len(p.entries),1)
        self.assertIn("result",p.entries[0].text)
        self.assertNotIn("secret",p.entries[0].text)
        self.assertTrue(p.warnings)

    def test_usage_only_no_tokens(self):
        p = log({"usage":{"input_tokens":100,"output_tokens":30}})
        self.assertFalse(p.entries)
        self.assertTrue(p.warnings)

    def test_multimedia_placeholder(self):
        p = log({"role":"user","content":[{"type":"image_url","image_url":{"url":"data:secret"}}]})
        self.assertNotIn("secret", p.entries[0].text)
        self.assertTrue(p.warnings)

    def test_markdown_fences_and_markers(self):
        p = parse_text('preamble\n## System\npolicy\n**User:** hello\n'
                       '### Tool call [lookup]\nargs\n工具输出：result\n'
                       '```text\nUser: inside fence\n```\nAssistant: done', 'markdown')
        self.assertEqual([e.kind for e in p.entries],
                         ["message","message","message","tool_call","tool_output","message"])
        self.assertEqual([e.role for e in p.entries], ["unknown","system","user","assistant","tool","assistant"])
        self.assertIn("User: inside fence",p.entries[4].text)
        self.assertEqual(p.entries[-1].line,11)

    def test_plain_no_marker(self):
        p = parse_text("ordinary text\nmore text", "text")
        self.assertEqual(len(p.entries),1)
        self.assertEqual(p.entries[0].role,"unknown")

    def test_utf8_bom_and_bad_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"x.txt"
            p.write_bytes(b"\xef\xbb\xbfUser: hi\xff")
            result = parse_file(p)
            self.assertEqual(result.entries[0].role,"user")
            self.assertIn("\ufffd", result.entries[0].text)
            self.assertTrue(result.warnings)

    def test_auto_formats(self):
        self.assertEqual(parse_text("hi",suffix=".md").format,"markdown")
        self.assertEqual(parse_text("hi",suffix=".ndjson").format,"jsonl")
        self.assertEqual(parse_text("{not JSON",suffix=".txt").format,"text")
        self.assertEqual(parse_text('{"content":"test"}').format,"jsonl")


class AnalysisTests(unittest.TestCase):
    def test_estimation_known_values(self):
        self.assertEqual(estimate_tokens("hello world"),4)
        self.assertEqual(estimate_tokens("你好，世界"),5)
        self.assertEqual(estimate_tokens(""),0)
        self.assertEqual(estimate_tokens("a\nb"),3)
        self.assertEqual(estimate_tokens("a b"),2)

    def test_cost_and_tool_ratio(self):
        r = analyze(log({"role":"system","content":"abcd"},
                        {"role":"assistant","content":"abcd"},
                        {"role":"tool","content":"你好"}),
                    Config(input_price=2,output_price=5))
        self.assertEqual(r["summary"]["estimated_tokens"],4)
        self.assertEqual(r["summary"]["tool_output_pct"],50)
        self.assertEqual(r["cost"]["single_pass_input_tokens"],3)
        self.assertEqual(r["cost"]["single_pass_output_tokens"],1)
        self.assertAlmostEqual(r["cost"]["single_pass_estimated_cost"],11/1e6)

    def test_full_duplicates_not_double_counted(self):
        text = "这是足够长的重复内容" * 6 + "\n" + "这是另一条重复内容" * 6
        r = analyze(log({"role":"user","content":text},{"role":"assistant","content":text}),
                    Config(repeat_min=20,reference_tokens=5))
        n = estimate_tokens(text)
        self.assertEqual(r["summary"]["repeated_tokens"],n)
        self.assertEqual(r["summary"]["duplicate_savings"],n-5)
        self.assertEqual(len(r["findings"]),1)
        self.assertEqual(r["findings"][0]["first_line"],1)
        self.assertEqual(r["findings"][0]["scope"],"entry")

    def test_long_repeated_line(self):
        shared="abcdefgh" * 20
        r=analyze(log({"role":"tool","content":shared+"\nonly1"},
                      {"role":"tool","content":shared+"\nonly2"}),
                  Config(repeat_min=20,reference_tokens=5,tool_budget=1000))
        self.assertEqual(r["findings"][0]["scope"],"line_in_entry")
        self.assertEqual(r["findings"][0]["segment"],1)

    def test_short_repeat_ignored(self):
        r=analyze(log({"role":"user","content":"ok"},{"role":"user","content":"ok"}))
        self.assertEqual(r["summary"]["repeated_tokens"],0)

    def test_tool_incremental_savings_and_invariants(self):
        content="数据"*200
        r=analyze(log({"role":"tool","content":content},{"role":"tool","content":content}),
                  Config(repeat_min=20,reference_tokens=10,tool_budget=100,input_price=10))
        s=r["summary"]
        self.assertEqual(s["estimated_tokens"],800)
        self.assertEqual(s["duplicate_savings"],390)
        self.assertEqual(s["tool_output_savings"],300)
        self.assertEqual(s["estimated_saved_tokens"],690)
        self.assertEqual(s["estimated_remaining_tokens"],110)
        self.assertAlmostEqual(r["cost"]["replay_estimated_saving"],690*10/1e6)
        for row in r["entries"]:
            self.assertEqual(row["estimated_tokens"],row["estimated_saved_tokens"]+row["estimated_remaining_tokens"])
            self.assertGreaterEqual(row["estimated_remaining_tokens"],0)
        self.assertEqual(sum(f["estimated_saved_tokens"] for f in r["findings"]),690)
        self.assertEqual(sum(v["tokens"] for v in r["by_role"].values()),800)
        self.assertEqual(sum(v["tokens"] for v in r["by_kind"].values()),800)

    def test_long_message_not_quantified(self):
        r=analyze(log({"role":"system","content":"政策"*100}), Config(long_message=100))
        self.assertEqual(r["findings"][0]["type"],"long_message")
        self.assertEqual(r["summary"]["estimated_saved_tokens"],0)

    def test_context_window(self):
        r=analyze(log({"role":"tool","content":"字"*400}),Config(context_window=200,tool_budget=100))
        self.assertEqual(r["context_scenario"]["full_log_replay_window_pct"],200)
        self.assertEqual(r["context_scenario"]["compressed_replay_window_pct"],50)
        self.assertTrue(r["warnings"])

    def test_empty_log(self):
        r=analyze(parse_text("", "text"))
        self.assertEqual(r["summary"]["estimated_tokens"],0)
        self.assertEqual(r["summary"]["tool_output_pct"],0)
        self.assertFalse(r["findings"])

    def test_zero_prices_and_invalid_configs(self):
        r=analyze(log({"role":"user","content":"test"}),Config(input_price=0,output_price=0))
        self.assertEqual(r["cost"]["single_pass_estimated_cost"],0)
        for kwargs in [{"input_price":float("nan")},{"output_price":float("inf")},
                       {"input_price":-1},{"repeat_min":12},{"tool_budget":1},
                       {"long_message":0},{"context_window":-5}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Config(**kwargs)


class ReportTests(unittest.TestCase):
    def test_escape_and_no_message_content(self):
        r=analyze(log({"role":"tool","name":"<script>injected</script>","content":"PRIVATE-SECRET"}),
                  source="<img src=x onerror=alert(1)>")
        html=render_html(r)
        self.assertNotIn("<script>",html)
        self.assertIn("&lt;script&gt;injected",html)
        self.assertNotIn("<img src=x",html)
        self.assertNotIn("PRIVATE-SECRET",html)
        self.assertNotIn("PRIVATE-SECRET",json.dumps(r,ensure_ascii=False))
        self.assertIn("Content-Security-Policy",html)
        parser=HTMLParser()
        parser.feed(html)
        parser.close()

    def test_json_html_files(self):
        r=analyze(log({"role":"user","content":"你好"}))
        with tempfile.TemporaryDirectory() as tmp:
            j,h=write_reports(r,Path(tmp)/"out")
            self.assertEqual(json.loads(j.read_text(encoding="utf-8")),r)
            doc=h.read_text(encoding="utf-8")
            for section in ["distribution","cost","findings","entries","warnings","assumptions"]:
                self.assertIn(f'id="{section}"',doc)
            self.assertTrue(doc.startswith("<!doctype html>"))
            self.assertTrue(doc.endswith("</html>"))


class IntegrationTests(unittest.TestCase):
    def cli(self,*args):
        return subprocess.run([sys.executable,"-m","llm_context_audit",*map(str,args)],
                              cwd=ROOT,capture_output=True,text=True)

    def test_cli_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            for file in ["agent.jsonl","agent.md","plain.txt"]:
                with self.subTest(file=file):
                    out=Path(tmp)/file
                    p=self.cli(ROOT/"samples"/file,"--out-dir",out)
                    self.assertEqual(p.returncode,0,p.stderr)
                    r=json.loads((out/"report.json").read_text(encoding="utf-8"))
                    self.assertGreater(r["summary"]["estimated_tokens"],0)
                    self.assertGreater(r["summary"]["tool_output_tokens"],0)
                    self.assertGreater(r["summary"]["estimated_saved_tokens"],0)
                    self.assertTrue((out/"report.html").exists())

    def test_strict_bad_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.cli(ROOT/"samples"/"agent.jsonl","--out-dir",tmp,"--strict")
            self.assertEqual(p.returncode,2)
            self.assertEqual(json.loads((Path(tmp)/"report.json").read_text())["summary"]["bad_jsonl_lines"],1)

    def test_cli_custom_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.cli(ROOT/"samples"/"agent.md","--out-dir",tmp,
                       "--input-price",7.5,"--output-price",14,"--currency","CNY","--tool-budget",100)
            self.assertEqual(p.returncode,0,p.stderr)
            r=json.loads((Path(tmp)/"report.json").read_text())
            self.assertEqual(r["cost"]["currency"],"CNY")
            self.assertEqual(r["cost"]["input_price"],7.5)
            self.assertEqual(r["assumptions"]["config"]["tool_budget"],100)

    def test_invalid_cli_prices_and_missing_file(self):
        p=self.cli(ROOT/"samples"/"agent.md","--input-price","nan")
        self.assertEqual(p.returncode,2)
        p=self.cli(ROOT/"samples"/"missing.md")
        self.assertEqual(p.returncode,1)

    def test_refuse_source_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"report.json"
            p.write_text('{"role":"user","content":"test"}\n')
            before=p.read_bytes()
            result=self.cli(p,"--out-dir",tmp)
            self.assertEqual(result.returncode,1)
            self.assertEqual(p.read_bytes(),before)


if __name__ == "__main__":
    unittest.main()
