"""AG-UI observers: stream public events, never raw customer or tool data."""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import suppress
from pathlib import Path

import ag_ui.core as events
from ag_ui.encoder import EventEncoder

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway, ToolOutcome, idempotency_key
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case


def event(kind: str, **fields):
    return getattr(events, kind + "Event")(**fields)


class ObservingGateway:
    def __init__(self, inner, put):
        self.inner, self.put = inner, put

    async def call(self, tool_name, *, case_id, **args):
        tid = uuid.uuid4().hex
        before = getattr(getattr(self.inner, "stats", None), "retries", 0)
        self.put(event("ToolCallStart", tool_call_id=tid, tool_call_name=tool_name))
        self.put(
            event("ToolCallArgs", tool_call_id=tid, delta=json.dumps({"case_id": case_id, **args}))
        )
        try:
            result = await self.inner.call(tool_name, case_id=case_id, **args)
        except Exception:
            self.put(event("ToolCallEnd", tool_call_id=tid))
            self.put(
                event(
                    "ToolCallResult",
                    tool_call_id=tid,
                    message_id=uuid.uuid4().hex,
                    content=json.dumps({"error": "Evidence source unavailable"}),
                )
            )
            raise
        self.put(event("ToolCallEnd", tool_call_id=tid))
        self.put(
            event(
                "ToolCallResult",
                tool_call_id=tid,
                message_id=uuid.uuid4().hex,
                content=json.dumps(
                    {
                        "evidence_ref": result["evidence_ref"],
                        "domain": result["domain"],
                        "found": result["data"].get("found", True),
                        "retries": getattr(getattr(self.inner, "stats", None), "retries", 0)
                        - before,
                    }
                ),
            )
        )
        return result

    async def try_call(self, tool_name, *, case_id, **args):
        from student_agent.resilience import GatewayError

        try:
            result = await self.call(tool_name, case_id=case_id, **args)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, str(exc), exc.idempotency_key)
        return ToolOutcome(True, result, None, None, idempotency_key(case_id, tool_name, args))

    async def list_tools(self):
        return await self.inner.list_tools()


class ObservingTrace:
    def __init__(self, inner, put):
        self.inner, self.put = inner, put
        self.steps = {}

    def emit(self, **kwargs):
        row = self.inner.emit(**kwargs)
        public = {
            k: row[k]
            for k in (
                "case_id",
                "event_type",
                "actor",
                "target",
                "decision_code",
                "occurred_at",
                "evidence_refs",
                "tool_name",
            )
            if k in row
        }
        if row["event_type"] == "task_assigned":
            step = row["target"] + ":" + uuid.uuid4().hex[:8]
            self.steps[row["target"]] = step
            self.put(event("StepStarted", step_name=step))
        elif row["event_type"] == "handoff":
            self.put(event("StepFinished", step_name=self.steps.pop(row["actor"])))
        self.put(event("StateDelta", delta=[{"op": "add", "path": "/timeline/-", "value": public}]))
        return row

    def close_steps(self):
        for name in self.steps.values():
            self.put(event("StepFinished", step_name=name))
        self.steps.clear()


def answer(output, question):
    q = question.lower()
    if any(w in q for w in ("bằng chứng", "evidence", "ref")) and "refund" not in q:
        return "Evidence: " + ", ".join(output["evidence_refs"])
    if any(w in q for w in ("trách nhiệm", "responsib", "ai chịu")):
        return "Bên chịu trách nhiệm: " + json.dumps(
            output["root_cause_analysis"]["responsible_parties"], ensure_ascii=False
        )
    if any(w in q for w in ("hoàn", "refund", "bao nhiêu")):
        return f"Đề xuất hoàn {output['financial_resolution']['recommended_refund_brl']:.2f} BRL."
    return (
        f"{output['case_id']}: {output['assessment']['primary_issue']}; "
        f"confidence {output['assessment']['confidence']}. Chỉ trả lời theo output hiện có; "
        "bạn có thể hỏi tiền hoàn, trách nhiệm hoặc bằng chứng."
    )


class AgentService:
    def __init__(self, root: Path, solver=solve_case):
        self.root, self.solver = root, solver
        self.outputs = {}
        self.active = set()

    async def stream(self, request, gateway=None, case=None, trace=None):
        tid, rid = request.thread_id, request.run_id
        yield event("RunStarted", thread_id=tid, run_id=rid)
        if tid in self.active:
            yield event("RunError", message="Thread already has an active run", code="THREAD_BUSY")
            return
        self.active.add(tid)
        queue = asyncio.Queue()
        task = None
        observer = None
        try:
            if tid in self.outputs and not (request.forwarded_props or {}).get("case_id"):
                question = request.messages[-1].content if request.messages else ""
                output = self.outputs[tid]
                text = answer(output, question)
            else:
                cid = (request.forwarded_props or {}).get("case_id")
                from .review import valid_case

                valid_case(cid or "")
                case = case or load_case_set(self.root).cases[cid]
                contracts = Contracts(self.root / "contracts/schemas")
                observer = ObservingTrace(
                    trace or TraceWriter(self.root / "traces/agui-trace.jsonl", contracts),
                    queue.put_nowait,
                )
                yield event(
                    "StateSnapshot", snapshot={"timeline": [], "output": None, "status": "running"}
                )

                async def work(raw):
                    observer.emit(case_id=cid, event_type="case_received", actor="coordinator")
                    result = await self.solver(
                        case, ObservingGateway(raw, queue.put_nowait), observer
                    )
                    contracts.validate_output(result, "AG-UI output")
                    observer.emit(case_id=cid, event_type="case_finalized", actor="coordinator")
                    return result

                async def run():
                    try:
                        if gateway is not None:
                            return await work(gateway)
                        settings = Settings.load(self.root)
                        async with connect_gateway(
                            settings.mcp_endpoint, settings.team_api_key, contracts
                        ) as raw:
                            return await work(ResilientGateway(raw))
                    finally:
                        observer.close_steps()
                        queue.put_nowait(None)

                task = asyncio.create_task(run())
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield item
                output = await task
                self.outputs[tid] = output
                yield event(
                    "StateDelta",
                    delta=[
                        {"op": "replace", "path": "/output", "value": output},
                        {"op": "replace", "path": "/status", "value": "done"},
                    ],
                )
                text = (
                    answer(output, "hoàn bao nhiêu") + " " + output["assessment"]["primary_issue"]
                )
            mid = uuid.uuid4().hex
            yield event("TextMessageStart", message_id=mid, role="assistant")
            yield event("TextMessageContent", message_id=mid, delta=text)
            yield event("TextMessageEnd", message_id=mid)
            yield event("RunFinished", thread_id=tid, run_id=rid)
        except Exception as exc:
            # Type is useful for diagnosis; exception text may contain credentials or raw data.
            yield event(
                "RunError",
                message=(
                    f"Investigation failed ({type(exc).__name__}); "
                    "check backend configuration and case scope."
                ),
                code="INVESTIGATION_FAILED",
            )
        finally:
            if task and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            self.active.discard(tid)


encoder = EventEncoder()
