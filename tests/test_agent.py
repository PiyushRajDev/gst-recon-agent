"""The agent loop is driven by a scripted client, so these tests need no API key."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from types import SimpleNamespace as Block

import anthropic
import pytest

from recon import engine
from recon.agent import ask, tools
from recon.agent.grounding import numbers_in, unsupported_amounts


class ScriptedClient:
    """Plays back replies and records what the loop sent."""

    def __init__(self, *replies: list[Block]) -> None:
        self.replies = list(replies)
        self.sent: list[dict] = []
        self.messages = self

    def create(self, **request: object) -> Block:
        self.sent.append(json.loads(json.dumps(request, default=vars)))
        return Block(content=self.replies.pop(0))


def say(text: str) -> list[Block]:
    return [Block(type="text", text=text)]


def use(name: str, **args: object) -> list[Block]:
    return [Block(type="tool_use", id="t1", name=name, input=args)]


def test_answer_uses_tool_results(demo) -> None:
    risk = f"{engine.summary(demo)['at_risk']:,.2f}"
    client = ScriptedClient(use("get_summary"), say(f"₹{risk} is at risk."))
    answer = ask(demo, "How much is at risk?", client)
    assert (answer.mode, answer.tools_used, answer.unverified_amounts) == (
        "agent",
        ["get_summary"],
        [],
    )
    result = client.sent[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and "at_risk" in result["content"]


def test_invented_amount_is_sent_back_then_flagged(demo) -> None:
    client = ScriptedClient(use("get_summary"), say("You lose ₹9,99,999."), say("Still ₹9,99,999."))
    answer = ask(demo, "How bad is it?", client)
    assert "₹9,99,999" in client.sent[2]["messages"][-1]["content"]
    assert answer.unverified_amounts == ["₹9,99,999"]


def test_corrected_answer_is_clean(demo) -> None:
    books = f"{engine.summary(demo)['books_tax']:.2f}"
    client = ScriptedClient(use("get_summary"), say("₹1 lakh"), say(f"₹{books}"))
    assert ask(demo, "Total credit?", client).unverified_amounts == []


def test_tool_errors_go_back_to_the_model(demo) -> None:
    client = ScriptedClient(use("run_sql", query="SELECT nope"), use("made_up"), say("Sorry."))
    ask(demo, "Anything?", client)
    assert client.sent[1]["messages"][-1]["content"][0]["is_error"] is True
    assert "Unknown tool" in client.sent[2]["messages"][-1]["content"][0]["content"]


def test_loop_stops(demo) -> None:
    client = ScriptedClient(*[use("get_summary")] * 20)
    assert "step limit" in ask(demo, "Loop?", client).text


def test_without_a_key_the_briefing_is_labelled(demo, monkeypatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    answer = ask(demo, "Summary?")
    assert answer.mode == "offline"
    assert "no API key" in answer.text


@pytest.mark.parametrize(
    "query",
    ["DELETE FROM invoices", "UPDATE run SET buyer = 'x'", "DROP TABLE matches", "PRAGMA writable_schema = 1",
     "ATTACH DATABASE '/tmp/x.db' AS x", "SELECT 1; SELECT 2", "CREATE TABLE t (a)"],
)  # fmt: skip
def test_sql_tool_only_reads(demo, query: str) -> None:
    before = demo.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    text, failed = tools.call(demo, "run_sql", {"query": query})
    assert failed, text
    assert demo.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == before


def test_sql_tool_limits_rows_and_time(demo, monkeypatch) -> None:
    result = tools.run_sql(demo, "SELECT a.id FROM invoices a, invoices b")
    assert len(result["rows"]) == tools.MAX_ROWS and result["truncated"]
    monkeypatch.setattr(tools, "MAX_SECONDS", 0.05)
    endless = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT MAX(i) FROM n"
    text, failed = tools.call(demo, "run_sql", {"query": endless})
    assert failed and "interrupted" in text


def test_every_tool_definition_has_a_working_handler(demo) -> None:
    gstin = demo.execute(
        "SELECT supplier_gstin FROM exceptions WHERE status = 'MISSING_IN_2B'"
    ).fetchone()[0]
    args = {"run_sql": {"query": "SELECT 1"}, "draft_supplier_message": {"supplier_gstin": gstin}}
    for tool in tools.DEFINITIONS:
        text, failed = tools.call(demo, tool["name"], args.get(tool["name"], {}))
        assert not failed, (tool["name"], text)


@pytest.mark.parametrize(
    ("answer", "missing"),
    [
        ("₹1,23,456.78", []), ("about ₹1.23 lakh", []), ("Rs. 1,23,457", []), ("₹0.01 crore", []),
        ("₹1.24 lakh", ["₹1.24 lakh"]), ("₹1,23,400", ["₹1,23,400"]), ("12 invoices", []),
    ],
)  # fmt: skip
def test_amounts_are_checked_at_the_precision_written(answer: str, missing: list[str]) -> None:
    assert unsupported_amounts(answer, numbers_in('{"tax": 123456.78}')) == missing


def test_sql_results_count_as_paise() -> None:
    assert unsupported_amounts("₹1,234.50", numbers_in('{"rows": [[123450]]}', paise=True)) == []


def test_requests_are_valid_for_the_real_sdk(demo) -> None:
    """Same loop through the Anthropic client, talking to a local stand-in for the API."""
    sent = []

    class Api(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            sent.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            first = len(sent) == 1
            tool = {"type": "tool_use", "id": "toolu_1", "name": "list_suppliers", "input": {}}
            text = {"type": "text", "text": "Chase the first supplier."}
            body = json.dumps(
                {
                    "id": "msg_1", "type": "message", "role": "assistant", "model": "m",
                    "content": [tool if first else text], "stop_sequence": None,
                    "stop_reason": "tool_use" if first else "end_turn",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }
            ).encode()  # fmt: skip
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Api)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        answer = ask(demo, "Who first?", anthropic.Anthropic(api_key="test", base_url=url))
    finally:
        server.shutdown()
    assert answer.text == "Chase the first supplier."
    assistant, tool_result = sent[1]["messages"][1:]
    assert assistant["content"][0]["id"] == tool_result["content"][0]["tool_use_id"] == "toolu_1"
