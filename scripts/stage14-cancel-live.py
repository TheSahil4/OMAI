import threading
import time

import httpx

result: dict[str, int] = {}


def synthesize() -> None:
    response = httpx.post(
        "http://127.0.0.1:8014/synthesize",
        data={"text": "Voice cancellation test. " * 120, "voice": "af_heart"},
        timeout=240,
    )
    result["status"] = response.status_code


thread = threading.Thread(target=synthesize)
thread.start()
time.sleep(0.4)
cancel = httpx.post("http://127.0.0.1:8014/cancel", timeout=10)
thread.join(240)
print(f"CANCEL={cancel.json()} SYNTH_STATUS={result.get('status')}")
if not cancel.json().get("cancelled") or result.get("status") == 200:
    raise SystemExit(1)
