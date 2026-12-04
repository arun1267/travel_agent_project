# Chat load and session consistency

Run date: 4 December 2026

## Findings

- Eight concurrent users completed all 344 requests at 67.9 successful chats/s and 134.3 ms p95. At 12 users, the first overloaded stage, 615 of 978 requests returned an application error. Successful throughput plateaued near 71 chats/s through 16 users.
- The agent's Bedrock admission gate permits eight model calls per process and rejects calls when its slots are occupied. The load test counted the chat response's outcome because the application returned these errors with HTTP 200. At higher concurrency, successful-response p95 rose to 1.03 s at 32 users and 3.27 s at 64 users. These results place the observed capacity breakpoint between 8 and 12 users for this workload.
- Conversation history can lose messages even when both responses report success. The controlled collision left one of two user messages missing while both assistant replies were stored.

## Load stages

| Concurrent users | Requests | Successful | Failure rate | p50 success (ms) | p95 success (ms) | p95 all (ms) | Attempts/s | Successes/s | Backend CPU (% of one core) | Peak sampled RSS (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 45 | 45 | 0% | 113.2 | 120.1 | 120.1 | 8.8 | 8.8 | 8.9 | 85.5 |
| 4 | 176 | 176 | 0% | 114.5 | 125.1 | 125.1 | 34.5 | 34.5 | 28.2 | 86.2 |
| 8 | 344 | 344 | 0% | 114.5 | 134.3 | 134.3 | 67.9 | 67.9 | 55.8 | 87.4 |
| 12 | 978 | 363 | 62.88% | 128.7 | 156.1 | 139.7 | 191.1 | 70.9 | 98.8 | 90.0 |
| 16 | 888 | 363 | 59.12% | 145.4 | 218.2 | 186.3 | 173.5 | 70.9 | 94.6 | 91.4 |
| 32 | 523 | 356 | 31.93% | 204.9 | 1030.6 | 990.0 | 99.1 | 67.5 | 67.7 | 91.6 |
| 64 | 414 | 348 | 15.94% | 327.1 | 3272.4 | 3183.5 | 72.2 | 60.7 | 58.3 | 92.0 |

The client made 3,368 measured requests during the ramp. At 12 users, fast error responses drove attempted throughput higher without a corresponding increase in successful work. The lower failure percentage at 64 users came with much higher latency and lower successful throughput.

## Same-session consistency

Ten ordinary bursts each at 2, 4, and 8 parallel requests shared one authenticated account and one session per burst. All 140 requests succeeded and all 280 expected user and assistant messages were present.

A separate test paused two requests immediately after each read the same saved history for its user-message append. Both requests returned the expected reply. One user message was missing from the final history. Each append in [TravelMemory](backend/memory.py#L82) reads the JSON history, modifies it, and writes it back. The later writer can overwrite the earlier writer's addition. The test verifies stored message presence and uniqueness. It does not assess reply quality, turn ordering, or tool-result consistency.

## Reproduce

Install the existing test dependencies, then run from the repository root:

```powershell
py -3.12 -m pip install -r testing/requirements.txt
py -3.12 testing/load_test.py --seconds 5 --output load-test-results.json
```

The [benchmark harness](testing/load_test.py) starts one Uvicorn worker on loopback and generates requests with HTTPX in a separate process on the same Windows host. Each simulated user makes one request at a time and sends its next request as soon as the previous one finishes. Each stage offers load for five seconds and drains outstanding requests before the next stage. Latency is measured from the client. Backend CPU is process CPU time divided by elapsed time, where 100% represents one fully used logical core. RSS is sampled approximately every 200 ms.

The run used the real FastAPI route, agent loop, telemetry, and local session store. Bedrock was replaced by a deterministic 100 ms response, authentication was seeded with synthetic accounts, and the test-only account rate limit was raised. Live provider calls, PostgreSQL, Redis network latency, and multiple backend workers were outside this run. Treat these short stages as a local baseline.

## Follow-up priorities

1. Make history appends atomic in both storage modes. If later replies must see earlier completed turns, coordinate the entire turn per session across workers. Repeat the controlled collision against Redis and more than one worker.
2. Track model-gate rejections separately from successful chats. Repeat longer stages around the observed threshold with staging dependencies before setting production concurrency or throughput targets.

