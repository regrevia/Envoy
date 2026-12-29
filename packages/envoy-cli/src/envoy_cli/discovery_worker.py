"""Enforce one wall-clock deadline across blocking extractors and Playwright."""

import json
import os
import subprocess
import sys
import tempfile
import time

from .collections import CollectionError, DiscoveryFailure, _discover_profile
from .process_control import stop_process


def run(request):
    seconds = request["max_work_seconds"]
    deadline = time.monotonic() + seconds
    # Windows TimeoutExpired does not carry partial pipe output. Keep the
    # stage in an anonymous temporary stream that also closes on cancellation.
    with tempfile.TemporaryFile() as stream, subprocess.Popen(
        [sys.executable, "-m", "envoy_cli.discovery_worker"],
        stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
    ) as process:
        timed_out = False
        try:
            process.communicate(json.dumps(request).encode(), timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if process.poll() is None:
                stop_process(process.pid, timeout=0.3)
                if process.poll() is None:
                    process.kill()
                process.wait()
        stream.seek(0)
        output = stream.read()
        if timed_out:
            stage = "browser" if b"browser" in output.splitlines() else "extractor"
            raise DiscoveryFailure(stage, f"Discovery exceeded max_work_seconds={seconds}", "budget_exceeded")
    try:
        result = json.loads(output.splitlines()[-1])
    except (IndexError, ValueError) as exc:
        raise DiscoveryFailure("worker", "Discovery worker returned no usable result") from exc
    if "error" in result:
        raise DiscoveryFailure(result["stage"], result["error"], result["code"])
    return result


def main():
    stage = "extractor"

    def report(name):
        nonlocal stage
        stage = name
        print(name, flush=True)

    try:
        request = json.load(sys.stdin)
        result = _discover_profile(**request, report=report)
    except CollectionError as exc:
        result = {"stage": stage, "error": str(exc), "code": getattr(exc, "code", "source_unavailable")}
    except Exception as exc:
        result = {"stage": stage, "error": f"Discovery failed ({type(exc).__name__})", "code": "source_unavailable"}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
