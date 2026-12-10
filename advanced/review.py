"""Read-only case review MCP Apps server; flags are a separate append-only journal."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

URI = "ui://case-review/review.html"
REASON = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")


def valid_case(case_id: str) -> str:
    if not CASE_ID_PATTERN.fullmatch(case_id):
        raise ValueError("Invalid case_id")
    return case_id


class ReviewStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.lock = threading.Lock()

    def cases(self):
        return sorted(
            p.stem
            for p in (self.root / "outputs").glob("*.json")
            if CASE_ID_PATTERN.fullmatch(p.stem)
        )

    def review(self, case_id: str):
        valid_case(case_id)
        output = json.loads((self.root / "outputs" / f"{case_id}.json").read_text("utf-8"))
        events = []
        path = self.root / "traces/trace.jsonl"
        if path.exists():
            for line in path.read_text("utf-8").splitlines():
                event = json.loads(line)
                if event["case_id"] == case_id:
                    events.append(event)
        links = {ref: [] for ref in output["evidence_refs"]}
        for event in events:
            if event["event_type"] == "tool_result_consumed":
                for ref in event.get("evidence_refs", []):
                    if ref in links and event["actor"] not in links[ref]:
                        links[ref].append(event["actor"])
        return {
            "case_id": case_id,
            "assessment": output["assessment"],
            "financial_resolution": output["financial_resolution"],
            "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": output["data_conflicts"],
            "timeline": [
                {k: e[k] for k in ("actor", "event_type", "decision_code", "occurred_at") if k in e}
                for e in events
            ],
            "evidence_refs": [
                {"ref": ref, "agents": agents or ["không liên kết"]}
                for ref, agents in links.items()
            ],
        }

    def flagged(self):
        path = self.root / "review/flags.jsonl"
        return (
            [json.loads(s) for s in path.read_text("utf-8").splitlines()] if path.exists() else []
        )

    def flag(self, case_id: str, reason_code: str):
        valid_case(case_id)
        if not REASON.fullmatch(reason_code):
            raise ValueError("Invalid reason_code")
        self.review(case_id)  # Require a real output before recording a flag.
        row = {"case_id": case_id, "reason_code": reason_code}
        with self.lock:
            if row not in self.flagged():
                path = self.root / "review/flags.jsonl"
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row) + "\n")
        return row


def build_server(root: Path | None = None):
    store = ReviewStore(root or Path.cwd())
    apps = Apps()
    apps.add_html_resource(URI, Path(__file__).with_name("review.html").read_text("utf-8"))

    @apps.tool(resource_uri=URI)
    def review_case(case_id: str) -> CallToolResult:
        data = store.review(case_id)
        text = (
            f"{case_id}: {data['assessment']['primary_issue']}; "
            f"BRL {data['financial_resolution']['recommended_refund_brl']}; "
            f"{len(data['timeline'])} trace events."
        )
        return CallToolResult(
            content=[TextContent(type="text", text=text)], structured_content=data
        )

    @apps.tool(resource_uri=URI, visibility=["app"])
    def flag_case(case_id: str, reason_code: str) -> dict:
        return store.flag(case_id, reason_code)

    server = MCPServer("case-review", extensions=[apps])

    @server.tool()
    def list_cases() -> dict:
        return {"case_ids": store.cases()}

    @server.tool()
    def list_flagged() -> dict:
        return {"flags": store.flagged()}

    return server


if __name__ == "__main__":
    build_server().run()
