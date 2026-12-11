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



## Chat admission follow-up

The API admits eight active chats per worker by default. Up to 64 additional chats can wait asynchronously for a slot for up to three seconds. A full queue or expired wait returns HTTP 503 with `Retry-After: 1`. The `chat_admission` log records queue wait on admission and distinguishes `queue_full` from `queue_timeout`. The wait budget starts after authentication and applies to admission. Client latency also includes transport, authentication, and chat execution.

A fresh before-and-after run used the same five-second stages, one Uvicorn worker, local session storage, and a 100 ms Bedrock stub. The pre-queue rerun had 12 failures out of 293 requests at 12 users (4.1%) and one out of 199 at 64 users (0.5%). The original run's failure percentages above were higher. With the queue, every measured request succeeded across all seven stages.

- At 12 users, successful throughput was 54.4 before and 54.7 chats per second with the queue. Successful p95 was 277 ms before and 284 ms with the queue.
- At 64 users, successful throughput was 28.3 before and 29.3 chats per second with the queue. Successful p95 was 5.23 s before and 5.38 s with the queue.

A second queued run used 12 slots per worker. Every measured request succeeded again. At 16 users, throughput rose from 43.7 to 68.2 successful chats per second and p95 fell from 838 ms to 487 ms. At 64 users, throughput rose from 29.3 to 38.0 chats per second and p95 fell from 5.38 s to 4.41 s. At 32 users, throughput stayed near 30 chats per second. The results vary by stage and use a stub model, so eight remains the default until live provider capacity is measured.

### Scaling the backend

- `TRAVEL_CHAT_CONCURRENCY` sets the active chat and simultaneous Bedrock call limits per worker. `TRAVEL_CHAT_QUEUE_SIZE` sets the number of waiting chats and accepts zero to disable waiting. `TRAVEL_CHAT_QUEUE_TIMEOUT` sets the maximum queue wait in seconds.
- `WEB_CONCURRENCY` sets the Uvicorn worker count in the backend container. Use Redis-backed authentication and conversation storage for multiple workers or replicas. Keep process-local storage on one worker.
- Multiply the per-worker limits by worker count and replica count when budgeting possible provider concurrency. For example, two workers at eight slots each can make up to sixteen simultaneous Bedrock calls. Request and token quotas also depend on model rounds, retries, and response lengths.
- Benchmark additional workers with real Redis and staging providers before increasing production capacity. Compare successful throughput, p95 latency, queue rejections, provider throttling, and resource utilization. If provider quotas bind first, increasing worker count can increase throttling.

## Concurrency retest · 11 December 2026

The current version_3 working tree completed all 1,413 measured chat requests across seven five-second stages at 1, 4, 8, 12, 16, 32 and 64 concurrent users. The benchmark used one local Uvicorn worker, eight active chat slots, in-memory sessions and a deterministic 100 ms Bedrock stub.

- At 12 users, all 179 requests succeeded. The original baseline had a 62.88% failure rate. Successful throughput was 34.7 chats/s and p95 was 1.10 s, compared with 70.9 chats/s and 156 ms in that baseline.
- At 16 users, all 378 requests succeeded at 72.6 chats/s and 240 ms p95. The original baseline had a 59.12% failure rate.
- At 32 and 64 users, all 194 and 256 requests succeeded. The original failure rates were 31.93% and 15.94%. The retest sustained 34.8 and 40.9 successful chats/s with p95 latency of 3.88 and 4.03 s.

All 140 requests in the 30 ordinary same-session bursts succeeded, with no missing, duplicated or mismatched messages. The controlled two-request overlap retained both user messages and their paired assistant replies. The original controlled collision lost one user message.

The retest reproduced the earlier queued run's zero-error result and verified the local history collision fix. Throughput and tail latency varied across the short runs. Repeat with the command in **Reproduce** and the default eight-slot limit. Live Render, Bedrock, Redis and multiple workers were outside this benchmark.
