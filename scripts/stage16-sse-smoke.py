from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import httpx

BASE_URL = "http://127.0.0.1:8000/api/v1/automation"


async def main() -> None:
    ready = asyncio.Event()
    sandbox = str((Path.cwd() / ".automation-sandbox").resolve())
    async with httpx.AsyncClient(timeout=20) as client:
        watcher_response = await client.post(f"{BASE_URL}/watchers", json={"path": sandbox, "recursive": False})
        watcher_response.raise_for_status()
        watcher_id = watcher_response.json()["watcher_id"]

        async def listen() -> dict[str, object]:
            event_name = ""
            async with client.stream("GET", f"{BASE_URL}/events", timeout=None) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.startswith("event: "):
                        event_name = line.removeprefix("event: ")
                        if event_name == "connected":
                            ready.set()
                        if event_name == "filesystem_changed":
                            return {"event": event_name}
            raise RuntimeError("Automation SSE stream ended before the filesystem event.")

        listener = asyncio.create_task(listen())
        try:
            await asyncio.wait_for(ready.wait(), timeout=5)
            folder_name = f"stage16-sse-{uuid4().hex[:10]}"
            plan_response = await client.post(
                f"{BASE_URL}/plan",
                json={"goal": f"create a folder named {folder_name}", "source": "verification"},
            )
            plan_response.raise_for_status()
            plan = plan_response.json()
            action = plan["actions"][0]
            grant_response = await client.post(
                f"{BASE_URL}/confirm",
                json={"plan_id": plan["plan_id"], "action_id": action["action_id"]},
            )
            grant_response.raise_for_status()
            token = grant_response.json()["token"]
            execution_response = await client.post(
                f"{BASE_URL}/execute",
                json={"plan_id": plan["plan_id"], "confirmations": {action["action_id"]: token}},
            )
            execution_response.raise_for_status()
            event = await asyncio.wait_for(listener, timeout=10)
            print({"execution": execution_response.json()["status"], "sse_event": event["event"]})
        finally:
            listener.cancel()
            await client.delete(f"{BASE_URL}/watchers/{watcher_id}")


if __name__ == "__main__":
    asyncio.run(main())
