"""Loopback chat load test with deterministic Bedrock and local session storage."""

import argparse
import asyncio
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from threading import Barrier, local
from time import perf_counter, process_time, sleep

import httpx


ROOT = Path(__file__).resolve().parents[1]
CONCURRENCY = (1, 4, 8, 12, 16, 32, 64)
MODEL_DELAY = 0.1
TOKEN = "load-account-"


def rss_mib():
    if sys.platform == "win32":
        from ctypes import POINTER, Structure, WinDLL, byref, c_size_t, sizeof
        from ctypes.wintypes import BOOL, DWORD, HANDLE

        class MemoryCounters(Structure):
            _fields_ = [("size", DWORD), ("page_faults", DWORD)] + [
                (name, c_size_t) for name in (
                    "peak_rss", "rss", "peak_paged_pool", "paged_pool",
                    "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile",
                )
            ]

        kernel = WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = HANDLE
        query = WinDLL("psapi").GetProcessMemoryInfo
        query.argtypes = (HANDLE, POINTER(MemoryCounters), DWORD)
        query.restype = BOOL
        counters = MemoryCounters()
        counters.size = sizeof(counters)
        if not query(HANDLE(kernel.GetCurrentProcess()), byref(counters), counters.size):
            raise OSError("GetProcessMemoryInfo failed")
        return counters.rss / 1024**2

    if sys.platform.startswith("linux"):
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / 1024**2

    raise RuntimeError("Resource sampling supports Windows and Linux")


def serve(port):
    sys.path.insert(0, str(ROOT / "backend"))
    os.environ["TRAVEL_AUTH_STORE"] = "memory"
    os.environ["TRAVEL_CHAT_RATE_LIMIT"] = "100000"
    os.environ["AWS_EC2_METADATA_DISABLED"] = "true"

    import uvicorn
    from unittest.mock import patch

    from auth import digest, get_auth_store, token_key
    from main import app
    import main
    from memory import TravelMemory

    class BedrockStub:
        def converse(self, **request):
            sleep(MODEL_DELAY)
            message = request["messages"][-1]["content"][0]["text"]
            marker = re.match(r"load-[\w-]+", message).group()
            return {
                "output": {"message": {"role": "assistant", "content": [
                    {"text": json.dumps({"answer": f"Ack {marker}", "itinerary": [], "attractions": []})},
                ]}},
                "stopReason": "end_turn",
                "usage": {"inputTokens": 100, "outputTokens": 12},
            }

    class RaceMemory(TravelMemory):
        """Pause two real append calls immediately after reading shared history."""

        rendezvous = Barrier(2, timeout=10)
        context = local()

        def append_message(self, session_id, role, content):
            self.context.pause = session_id.endswith(":forced") and role == "user"
            try:
                super().append_message(session_id, role, content)
            finally:
                self.context.pause = False

        def get_messages(self, session_id):
            history = super().get_messages(session_id)
            if getattr(self.context, "pause", False):
                self.rendezvous.wait()
            return history

    store = get_auth_store()
    memory = RaceMemory(client=store)
    for user in range(max(CONCURRENCY)):
        store.set(token_key(f"{TOKEN}{user}"), digest(f"user-{user}"), ex=3600)

    with patch("agent.boto3.client", return_value=BedrockStub()):
        agent = main.TravelAgent(tools=main.get_tools(), memory=memory)
    main.get_agent = lambda: agent

    @app.get("/_benchmark/resources")
    async def resources():
        return {"cpu_seconds": process_time(), "wall_seconds": perf_counter(), "rss_mib": rss_mib()}

    @app.post("/_benchmark/session/{user}/{session}")
    def seed(user: int, session: str):
        owner = digest(f"user-{user}")
        store.set(f"travel:session:{owner}:{session}", "1", ex=3600)
        return {"session": session}

    @app.get("/_benchmark/session/{user}/{session}")
    def history(user: int, session: str):
        return memory.get_messages(f"{digest(f'user-{user}')}:{session}")

    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")


async def chat(client, user, session, marker):
    started = perf_counter()
    try:
        response = await client.post(
            "/api/chat", headers={"Authorization": f"Bearer {TOKEN}{user}"},
            json={"message": marker, "session_id": session},
        )
        if response.status_code != 200:
            return (perf_counter() - started) * 1000, f"HTTP {response.status_code}"
        body = response.json()
        if body["outcome"] != "success":
            outcome = body["outcome"]
        elif body["answer"] != f"Ack {marker}" or body["session_id"] != session:
            outcome = "incorrect_response"
        else:
            outcome = "success"
    except (httpx.HTTPError, ValueError, KeyError) as error:
        outcome = type(error).__name__
    return (perf_counter() - started) * 1000, outcome


async def seed(client, user, session):
    response = await client.post(f"/_benchmark/session/{user}/{session}")
    response.raise_for_status()


def percentile(samples, fraction):
    return round(sorted(samples)[math.ceil(fraction * len(samples)) - 1], 1) if samples else None


async def stage(client, users, seconds):
    for user in range(users):
        await seed(client, user, f"stage-{users}")
    start_resource = (await client.get("/_benchmark/resources")).json()
    samples = [start_resource]
    done = asyncio.Event()
    release = asyncio.Event()

    async def sample_process():
        while not done.is_set():
            await asyncio.sleep(0.2)
            samples.append((await client.get("/_benchmark/resources")).json())

    async def worker(user):
        await release.wait()
        results = []
        while perf_counter() < deadline:
            result = await chat(client, user, f"stage-{users}", f"load-{users}-{user}-{len(results)}")
            results.append(result)
        return results

    tasks = [asyncio.create_task(worker(user)) for user in range(users)]
    sampling = asyncio.create_task(sample_process())
    started = perf_counter()
    deadline = started + seconds
    release.set()
    batches = await asyncio.gather(*tasks)
    elapsed = perf_counter() - started
    end_resource = (await client.get("/_benchmark/resources")).json()
    done.set()
    await sampling
    results = [result for batch in batches for result in batch]
    timings = [latency for latency, outcome in results if outcome == "success"]
    outcomes = Counter(outcome for _, outcome in results)
    accepted = outcomes["success"]
    cpu = end_resource["cpu_seconds"] - start_resource["cpu_seconds"]
    wall = end_resource["wall_seconds"] - start_resource["wall_seconds"]
    return {
        "users": users, "seconds": round(elapsed, 2), "requests": len(results),
        "success": accepted, "failure_pct": round(100 * (1 - accepted / len(results)), 2),
        "outcomes": dict(outcomes), "p50_ms": percentile(timings, 0.5),
        "p95_ms": percentile(timings, 0.95),
        "all_p95_ms": percentile([latency for latency, _ in results], 0.95),
        "requests_per_second": round(len(results) / elapsed, 1),
        "successful_per_second": round(accepted / elapsed, 1),
        "cpu_one_core_pct": round(100 * cpu / wall, 1),
        "peak_rss_mib": round(max(row["rss_mib"] for row in [*samples, end_resource]), 1),
    }


async def shared_session(client, parallel, runs, *, forced=False):
    result = {"parallel": parallel, "runs": runs, "failed_responses": 0, "inconsistent_runs": 0,
              "missing_users": 0, "missing_assistants": 0, "extra_messages": 0}
    for run in range(runs):
        session = "forced" if forced else f"shared-{parallel}-{run}"
        await seed(client, 0, session)
        markers = [f"load-shared-{parallel}-{run}-{i}" for i in range(parallel)]
        responses = await asyncio.gather(*(chat(client, 0, session, marker) for marker in markers))
        result["failed_responses"] += sum(outcome != "success" for _, outcome in responses)
        history = (await client.get(f"/_benchmark/session/0/{session}")).json()
        actual = Counter((message["role"], message["content"]) for message in history)
        expected = Counter(
            item for marker in markers for item in (("user", marker), ("assistant", f"Ack {marker}"))
        )
        missing = expected - actual
        extra = actual - expected
        result["inconsistent_runs"] += bool(missing or extra)
        result["missing_users"] += sum(count for (role, _), count in missing.items() if role == "user")
        result["missing_assistants"] += sum(count for (role, _), count in missing.items() if role == "assistant")
        result["extra_messages"] += extra.total()
    return result


async def benchmark(server, port, seconds):
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", timeout=15, trust_env=False,
        limits=httpx.Limits(max_connections=80, max_keepalive_connections=80),
    ) as client:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError(f"Local benchmark server exited with code {server.returncode}")
            try:
                (await client.get("/health")).raise_for_status()
                break
            except httpx.ConnectError:
                await asyncio.sleep(0.1)
        else:
            raise RuntimeError("Local benchmark server did not become ready")

        await seed(client, 0, "warmup")
        for i in range(3):
            _, outcome = await chat(client, 0, "warmup", f"load-warmup-{i}")
            if outcome != "success":
                raise RuntimeError(f"Warm-up chat failed: {outcome}")

        stages = []
        for concurrency in CONCURRENCY:
            row = await stage(client, concurrency, seconds)
            stages.append(row)
            print(json.dumps(row), flush=True)
        natural = [await shared_session(client, parallel, 10) for parallel in (2, 4, 8)]
        forced = await shared_session(client, 2, 1, forced=True)
        return {"stages": stages, "same_session": natural, "forced_overlap": forced,
                "target_seconds_per_stage": seconds, "bedrock_delay_ms": MODEL_DELAY * 1000}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=5)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--serve", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve:
        serve(args.serve)
        return
    if args.seconds <= 0:
        parser.error("--seconds must be positive")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, __file__, "--serve", str(port)],
        stdout=subprocess.DEVNULL,
    )
    try:
        results = asyncio.run(benchmark(server, port, args.seconds))
    finally:
        server.terminate()
        server.wait(timeout=10)
    output = json.dumps(results, indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()

