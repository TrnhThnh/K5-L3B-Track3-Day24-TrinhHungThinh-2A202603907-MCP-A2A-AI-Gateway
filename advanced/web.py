"""Local demo host for MCP Apps and AG-UI. Bind to loopback only."""

from __future__ import annotations

from pathlib import Path

from ag_ui.core import RunAgentInput
from mcp import Client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .agui import AgentService, encoder
from .review import URI, build_server

ROOT = Path.cwd()
service = AgentService(ROOT)
review_server = build_server(ROOT)


async def index(request):
    return HTMLResponse(Path(__file__).with_name("index.html").read_text("utf-8"))


async def resource(request):
    async with Client(review_server) as client:
        result = await client.read_resource(URI)
    return HTMLResponse(
        result.contents[0].text,
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"
            )
        },
    )


async def rpc(request: Request):
    body = await request.json()
    name = body.get("name")
    if name not in {"review_case", "flag_case", "list_cases", "list_flagged"}:
        return JSONResponse({"error": "Unknown tool"}, status_code=400)
    try:
        async with Client(review_server) as client:
            result = await client.call_tool(name, body.get("arguments", {}))
        return JSONResponse(result.model_dump(by_alias=True, mode="json", exclude_none=True))
    except Exception:
        return JSONResponse({"error": "Review request rejected"}, status_code=400)


async def run(request: Request):
    try:
        data = RunAgentInput.model_validate(await request.json())
    except ValueError:
        return JSONResponse({"error": "Invalid RunAgentInput"}, status_code=400)

    async def stream():
        async for item in service.stream(data):
            yield encoder.encode(item)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


app = Starlette(
    routes=[
        Route("/", index),
        Route("/review-ui", resource),
        Route("/rpc", rpc, methods=["POST"]),
        Route("/run", run, methods=["POST"]),
    ]
)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8010, log_level="warning")
