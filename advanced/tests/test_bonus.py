import asyncio
import json
from pathlib import Path

from advanced.agui import AgentService
from advanced.review import URI, ReviewStore, build_server
from ag_ui.core import RunAgentInput
from mcp import Client

from student_agent.contracts import Contracts
from student_agent.trace import TraceWriter

ROOT = Path(__file__).resolve().parents[2]
CID = "CASE_001"


def output():
    from student_agent.fallback import insufficient_evidence_output

    return insufficient_evidence_output(
        CID, reason="MISSING_ORDER", evidence_refs=["ev_" + "a" * 25]
    )


def fixture(root):
    (root / "outputs").mkdir()
    (root / "traces").mkdir()
    (root / "outputs" / f"{CID}.json").write_text(json.dumps(output()), encoding="utf-8")
    (root / "traces/trace.jsonl").write_text("", encoding="utf-8")


def test_review_in_process(tmp_path):
    fixture(tmp_path)

    async def check():
        async with Client(build_server(tmp_path)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            resource = await client.read_resource(URI)
            assert resource.contents[0].mime_type == "text/html;profile=mcp-app"
            result = await client.call_tool("review_case", {"case_id": CID})
            assert result.structured_content["evidence_refs"][0]["agents"] == ["không liên kết"]
            assert result.content[0].text
            for _ in range(2):
                await client.call_tool("flag_case", {"case_id": CID, "reason_code": "CHECK_REFUND"})
            assert len(ReviewStore(tmp_path).flagged()) == 1
            bad = await client.call_tool("review_case", {"case_id": "../secrets"})
            assert bad.is_error
            bad = await client.call_tool("flag_case", {"case_id": CID, "reason_code": "bad"})
            assert bad.is_error

    asyncio.run(check())


class Gateway:
    async def call(self, tool_name, *, case_id, **args):
        return {
            "evidence_ref": "ev_" + "a" * 25,
            "domain": "order",
            "data": {"found": False, "secret": "NEVER_STREAM_THIS"},
        }


async def solver(case, gateway, trace):
    cid = case["case_id"]
    trace.emit(
        case_id=cid,
        event_type="task_assigned",
        actor="coordinator",
        target="order-agent",
        decision_code="LOOKUP_ORDER",
    )
    result = await gateway.call("get_order", case_id=cid, order_id="order1")
    trace.emit(
        case_id=cid,
        event_type="tool_result_consumed",
        actor="order-agent",
        tool_name="get_order",
        evidence_refs=[result["evidence_ref"]],
    )
    trace.emit(
        case_id=cid,
        event_type="handoff",
        actor="order-agent",
        target="coordinator",
        decision_code="ORDER_NOT_FOUND",
    )
    trace.emit(
        case_id=cid, event_type="verification_completed", actor="verifier", decision_code="PASS"
    )
    return output()


def request(followup=False):
    return RunAgentInput(
        thread_id="thread-1",
        run_id="run-2" if followup else "run-1",
        messages=[{"id": "m1", "role": "user", "content": "hoàn bao nhiêu?"}],
        forwarded_props={} if followup else {"case_id": CID},
    )


def test_agui_order_state_chat_and_privacy(tmp_path):
    async def check():
        service = AgentService(ROOT, solver)
        trace = TraceWriter(tmp_path / "demo.jsonl", Contracts(ROOT / "contracts/schemas"))
        rows = [
            e.model_dump(by_alias=True, mode="json")
            async for e in service.stream(request(), Gateway(), {"case_id": CID}, trace)
        ]
        assert rows[0]["type"] == "RUN_STARTED"
        assert rows[-1]["type"] == "RUN_FINISHED"
        assert "NEVER_STREAM_THIS" not in json.dumps(rows)
        tools, steps, messages = {}, {}, {}
        state = {}
        for row in rows:
            kind = row["type"]
            if kind.startswith("TOOL_CALL_"):
                tools.setdefault(row["toolCallId"], []).append(kind)
            if kind.startswith("STEP_"):
                steps.setdefault(row["stepName"], []).append(kind)
            if kind.startswith("TEXT_MESSAGE_"):
                messages.setdefault(row["messageId"], []).append(kind)
            if kind == "STATE_SNAPSHOT":
                state = row["snapshot"]
            if kind == "STATE_DELTA":
                for op in row["delta"]:
                    if op["path"] == "/timeline/-":
                        state["timeline"].append(op["value"])
                    else:
                        state[op["path"].strip("/")] = op["value"]
        assert tools and all(
            v == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
            for v in tools.values()
        )
        assert steps and all(v == ["STEP_STARTED", "STEP_FINISHED"] for v in steps.values())
        assert all(
            v == ["TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"]
            for v in messages.values()
        )
        assert state["status"] == "done" and state["output"]["case_id"] == CID
        assert {
            "task_assigned",
            "tool_result_consumed",
            "handoff",
            "verification_completed",
            "case_finalized",
        } <= {r["event_type"] for r in state["timeline"]}
        follow = [
            e.model_dump(by_alias=True, mode="json") async for e in service.stream(request(True))
        ]
        assert any(
            "0.00 BRL" in r.get("delta", "") for r in follow if r["type"] == "TEXT_MESSAGE_CONTENT"
        )
        assert not any(r["type"].startswith("TOOL_CALL") for r in follow)

    asyncio.run(check())


def test_agui_error_is_terminal(tmp_path):
    async def broken(case, gateway, trace):
        await solver(case, gateway, trace)
        raise NotImplementedError("private credential NEVER_STREAM_THIS")

    async def check():
        service = AgentService(ROOT, broken)
        rows = [
            e.model_dump(by_alias=True, mode="json")
            async for e in service.stream(
                request(),
                Gateway(),
                {"case_id": CID},
                TraceWriter(tmp_path / "error.jsonl", Contracts(ROOT / "contracts/schemas")),
            )
        ]
        assert rows[0]["type"] == "RUN_STARTED"
        assert rows[-1]["type"] == "RUN_ERROR"
        assert len([e for e in rows if e["type"] in {"RUN_ERROR", "RUN_FINISHED"}]) == 1
        assert "NEVER_STREAM_THIS" not in json.dumps(rows)

    asyncio.run(check())
