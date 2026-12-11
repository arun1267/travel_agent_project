# TravelBuddy

TravelBuddy is a travel planner for trips within India. The Python agent
searches for flights, hotels, restaurants, and attractions, then
uses Amazon Bedrock to draft an itinerary and explain a Python-calculated
budget. After signing in, travellers can send trip requests and follow-ups
through the React app. FastAPI protects access to each chat session. Search
results appear in the Flights, Hotels, Restaurants, and Places to Visit tabs.
Place cards link to Maps and let travellers ask the assistant about a
specific attraction.

## Application URL and screenshots

- Local application after starting Compose: [http://localhost:5173](http://localhost:5173).
- Public application URL: pending a successful Render deployment and smoke test.

The screenshots were captured from the local production frontend build. The
planner uses sample trip data.

<details>
<summary>Sign-in screen</summary>

![TravelBuddy sign-in screen](docs/screenshots/sign-in.png)

</details>

![TravelBuddy chat planner with a sample Goa itinerary and attractions](docs/screenshots/planner.png)

## Run with Docker Compose

Install Docker Engine with the Compose v2 plugin, or Docker Desktop with Linux containers enabled. Run the following commands from the cloned repository root.

1. Copy the root `.env.example` to `.env`. Use `cp .env.example .env` on macOS/Linux or `Copy-Item .env.example .env` in PowerShell.
2. Set a strong `POSTGRES_PASSWORD` for the new local database. Enter your `APIFY_TOKEN`, `SERPAPI_KEY`, and `GEOAPIFY_KEY`. Set `AWS_REGION` and `BEDROCK_MODEL_ID` for a model your AWS identity can invoke. For local use, supply `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, plus `AWS_SESSION_TOKEN` for temporary credentials. If you already use `backend/.env`, copy the provider settings into the root file. Compose supplies its own internal database and Redis addresses.
3. Build and start all four services:

   ```sh
   docker compose up --build
   ```

4. Open [TravelBuddy](http://localhost:5173) and create an account. If port 5173 is occupied, set `FRONTEND_PORT` in the root file and open that port instead.

The frontend serves the production React build and proxies `/api/` to FastAPI on the same origin. Only the frontend publishes a host port. PostgreSQL and Redis start first. FastAPI applies the account and trip schema and checks database access, Redis connectivity, and provider configuration at `/ready`. Compose starts the frontend after the backend is healthy. Provider credentials are injected into the backend at runtime. Keep the root `.env` private.

Check the app through the same origin as the browser:

```sh
curl -fsS http://localhost:5173/health
curl -fsS http://localhost:5173/ready
```

Open [Swagger UI](http://localhost:5173/docs) for the API and
[OpenAPI JSON](http://localhost:5173/openapi.json) for the machine-readable schema.
If you changed `FRONTEND_PORT`, update these URLs.

Use `docker compose ps` to check service health and `docker compose logs backend` to diagnose startup failures. Use `docker compose down` to stop the stack. Named volumes retain PostgreSQL accounts and saved trips, and Redis session and cache data, across restarts. The PostgreSQL image uses the initial password when it creates the volume. Rotate an existing database user's password in PostgreSQL before updating the root file.

## System architecture

```mermaid
flowchart LR
    Browser["Browser"]
    subgraph Hosted["Docker Compose or Render"]
        direction LR
        Proxy["Public frontend container<br/>Nginx + React build"]
        subgraph Backend["Private FastAPI container"]
            API["FastAPI routes"]
            Auth["Authentication and session ownership"]
            Agent["Travel agent and budget calculator"]
            Tools["Travel tools and airport lookup"]
            Telemetry["Structured logs"]
            API --> Auth
            API --> Agent
            API -->|"Direct searches"| Tools
            Agent --> Tools
            API --> Telemetry
            Agent --> Telemetry
            Tools --> Telemetry
        end
        PG[("PostgreSQL<br/>accounts, plans, preferences")]
        Redis[("Redis / Render Key Value<br/>tokens, rate limits, chat history, search cache")]
        Proxy -->|"Same-origin API, health and docs"| API
        Auth --> PG
        API -->|"Account-scoped plans and preferences"| PG
        Auth --> Redis
        Agent <-->|"Read and write session state"| Redis
        Tools <-->|"Search cache"| Redis
    end
    Browser <-->|"React UI and API requests"| Proxy
    Browser --> Images["Wikipedia and Unsplash images"]
    Agent <-->|"Converse and tools"| Bedrock["Amazon Bedrock"]
    Tools --> Apify["Apify flights"]
    Tools --> SerpApi["SerpApi hotels"]
    Tools --> Geoapify["Geoapify geocoding and places"]
    Telemetry --> Logs["Container stdout"]
```

### Technology stack

| Technology | Role and reason for choosing it |
| --- | --- |
| React and Vite | Component-based planner, chat, and result tabs with a fast development server and a static production build. |
| Nginx | Serves the React build and proxies API requests on the same origin, so the browser can use one public URL. |
| Python 3.12, FastAPI, Pydantic, and Uvicorn | Typed HTTP and model-response validation, generated OpenAPI docs, and a small ASGI runtime for container deployment. |
| Amazon Bedrock Converse and Boto3 | Managed model inference with structured tool calls and AWS credentials. Python retains control of validation, search execution, and budget arithmetic. |
| PostgreSQL and Psycopg | Durable accounts, saved plans, and preferences with relational ownership and transactional writes. |
| Redis and redis-py | Shared low-latency state with expiry for sessions, rate limits, and cached results. Render Key Value provides the Redis-compatible interface on Render. |
| Requests, airportsdata, Apify, SerpApi, and Geoapify | HTTP access to flight, hotel, and location data, with local IATA lookup for route validation. |
| Docker, Compose, and Render | Reuse the backend and frontend images across local development and the hosted configuration. Compose starts a local stack and Render supplies HTTPS and managed datastores. |
| pytest, Playwright, and GitHub Actions | Deterministic agent and API tests, browser regression tests, and repeatable CI with disposable services. |
| JSON logging | Request IDs correlate model usage, costs, search calls, timings, and cache outcomes in container logs. |

### Project layout

```text
travel_agent_project/
├── backend/
│   ├── main.py, auth.py, trips.py          # HTTP API and account data
│   ├── agent.py, prompt.py                 # Bedrock tool loop and prompts
│   ├── tools.py, tool_arguments.py          # Travel tools and validation
│   ├── memory.py, reliability.py, log.py   # Session state, cache, telemetry
│   ├── database.py, schema.sql             # PostgreSQL schema and migration
│   └── Dockerfile, requirements.txt
├── frontend/
│   ├── src/                               # React screens and API client
│   ├── e2e/                               # Playwright browser tests
│   └── Dockerfile, nginx.conf
├── testing/
│   ├── test_*.py                           # Backend and integration tests
│   ├── evaluation_cases.json, reports/     # AI evaluation dataset and results
│   └── load_test.py                        # Local concurrent HTTP benchmark
├── docs/screenshots/
├── .github/workflows/backend-tests.yml
├── docker-compose.yml
├── render.yaml
└── LOAD_TEST_RESULTS.md
```

## Agent execution flow

```mermaid
sequenceDiagram
    participant UI as React planner
    participant API as FastAPI
    participant Redis
    participant Agent as Travel agent
    participant Model as Bedrock Converse
    participant Tools as Travel tools
    UI->>API: POST /api/chat with token and trip or follow-up
    API->>Redis: Check token, rate limit, and session ownership
    API->>Agent: Validated request and session
    Agent->>Redis: Load history and latest search results
    Agent->>Redis: Persist user message
    loop Until final reply or round limit
        Agent->>Model: Send messages and tool schemas
        alt Model requests travel searches
            Model-->>Agent: Tool names and arguments
            Agent->>Agent: Validate, deduplicate, and schedule searches
            Agent->>Tools: Run independent searches concurrently
            Tools->>Redis: Check shared search cache
            opt Cache miss or unreadable entry
                Tools->>Tools: Call provider and normalize results
                Tools->>Redis: Cache successful provider result
            end
            Tools-->>Agent: Results or per-tool errors
            Agent->>Redis: Save latest structured results
            Agent->>Agent: Calculate budget from available results
        else Model supplies final reply
            Model-->>Agent: Answer and itinerary
        end
    end
    Agent->>Redis: Persist assistant message
    Agent-->>API: Answer, results, budget, and outcome
    API-->>UI: Validated response and session ID
```

1. The app sends a bearer token with the chat request. FastAPI validates
   the token, applies the rate limit, and creates a session or verifies
   ownership of an existing one. The trip form supplies structured route,
   dates, trip type, traveller count, and budget.
2. The agent loads session history from Redis and sends the request and
   available tool schemas to Bedrock Converse. The dispatcher checks each
   model-generated tool name, argument type, range, and date before running
   the search. Python runs independent searches in the same tool batch on
   up to four worker threads. Each provider call uses synchronous HTTP.
   A later tool batch starts after the current batch finishes.
3. The tools resolve airport codes and destinations, normalize provider
   results, and rank flights by fare and hotels by total stay price.
   For a round trip, the flight tool runs the outbound search first and the
   return search second. Each leg has its own fare and up to five options.
   A standalone one-way search returns up to six options.
4. Python calculates the budget using the trip form and the structured
   search results. It uses the stay duration and traveller count when known.
   Food, local transport, and miscellaneous rates are estimates. When any
   cost is missing, the calculation reports a subtotal and lists missing costs.
5. Bedrock drafts the itinerary from the search results. Python appends the
   round-trip flight lists and search notices. A failed search can leave other
   results usable, and a Bedrock timeout can return a partial summary.
6. Redis stores chat messages and the latest structured results per search
   type, with a six-hour expiry. Follow-ups receive the exact saved flight and
   hotel details from that session, including return option order, flight
   times, fares, nightly rates, and total stay prices when available.

## Integrations

- **Amazon Bedrock Converse via Boto3** handles tool selection and natural
  language responses. The default model is `amazon.nova-lite-v1:0`. Select a
  model available to your AWS identity and region. The identity needs
  `bedrock:InvokeModel`. [AWS Converse documentation](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html)
- **Apify** supplies domestic Indian flight options and indicative fares through the
  [Google Flights Scraper actor](https://apify.com/famed_bonobo/google-flights-scraper).
  Actor runs use your Apify usage credits.
- **SerpApi** supplies Google Hotels search results.
  [Google Hotels API](https://serpapi.com/google-hotels-api)
- **Geoapify** geocodes the destination and queries its Places API for nearby
  restaurants and attractions. The geocoding result also supplies the
  destination snapshot.
- **Redis** stores chat history, search results, and, by default, access tokens,
  session ownership, and rate counters. Redis-backed authentication requires a
  reachable Redis server. Local memory mode supports sign-in without Redis.
- **Wikipedia and Unsplash** supply destination images for the React app.

## Local setup

### Terminal 1 · Python backend

Use Python 3.12 to match CI. From the repository root, create the Conda
environment once if you use Conda. If you already have `bot`, activate it.

```powershell
conda create --name bot python=3.12 -y
conda activate bot
python --version
```

With your Python environment active, run:

```powershell
python -m pip install -r backend/requirements.txt
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
```

Fill in the server-side configuration using
[`backend/.env.example`](backend/.env.example). Run the copy command for a new
setup and keep existing credentials in your local `backend/.env`.

- Set `APIFY_TOKEN` for Indian domestic flights, `SERPAPI_KEY` for hotels,
  and `GEOAPIFY_KEY` for attractions and restaurants.
  Create an Apify personal API token in **Settings → API & Integrations**.
  Restart the backend after updating `backend/.env`.
- Set `AWS_REGION` and `BEDROCK_MODEL_ID` for your Bedrock setup. Authenticate
  with an AWS profile, an attached IAM role, or the AWS credential variables
  in the template. Temporary AWS credentials also require `AWS_SESSION_TOKEN`.
- Start Redis locally or set `REDIS_URL` to a reachable instance. The default
  URL is `redis://localhost:6379/0`.
- Set both `BEDROCK_INPUT_USD_PER_MILLION` and
  `BEDROCK_OUTPUT_USD_PER_MILLION` to enable cost estimates in JSON logs.

Keep real credentials out of Git and out of Vite variables. The API loads
`backend/.env` without overriding existing process environment variables.
Use a local Redis URL when running outside Render's private network.

Set `DATABASE_URL` in the backend environment to your PostgreSQL connection string.
Before starting the API, run `python backend/database.py` from the project root.
It creates the three tables and imports existing salted hashes from `backend/login.json`
(or `TRAVEL_ACCOUNTS_FILE`) in one transaction. Pause legacy signups during cutover.
Sign in through the frontend as usual. Authenticated endpoints under `/api/me`
in Swagger (`/docs`) support saved plans and preferences.

For local development without Redis, set `TRAVEL_AUTH_STORE=memory` in
`backend/.env` and restart the API. Use one backend worker. Accounts
survive a restart. Tokens, rate counters, chat sessions, and saved search
results stay in the backend process and reset on restart. Use the Redis
store when deploying.

Start the API from the repository root:

```powershell
python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload
```

Open [Swagger UI](http://127.0.0.1:8000/docs) to try the API.

### Terminal 2 · React frontend

With Node.js and npm installed, run the following from the repository root:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open the local URL printed by Vite, usually `http://localhost:5173/`.
Start the backend in a separate terminal. The frontend defaults to
`http://localhost:8000`. Set `VITE_API_BASE_URL` to your API origin before
starting or building Vite if you use a different address.

## API documentation

The generated contract is at `/openapi.json` and the interactive UI is at
`/docs` on the Compose or Render frontend origin, or directly on FastAPI
during native development. Requests and responses use JSON unless an endpoint
returns HTTP 204.

- `GET /health` checks the HTTP process without contacting providers.
- `GET /ready` returns HTTP 200 when the PostgreSQL users table is accessible,
  provider configuration is present, and Redis responds. It returns HTTP 503
  with the failed check names when a dependency is unavailable. Local memory
  mode reports Redis as skipped. The check makes no paid provider calls and
  does not verify credentials with Bedrock or the travel providers.
- `GET /api/cities` lists Indian airport cities for the trip form.
- `POST /api/auth/signup` creates an account from `username` and `password`.
  Usernames are case-insensitive. Passwords must have at least 12 characters.
- `POST /api/auth/login` accepts `username` and `password` and returns a
  bearer access token valid for one hour. `POST /api/auth/logout` revokes it.
  Send `Authorization: Bearer <access_token>` for chat, searches, and sign-out.
- `POST /api/chat` accepts `message`, `session_id`, and optional `trip`.
  Omit `session_id` for a new conversation and reuse the returned
  `session_id` for follow-ups. Only the signed-in owner can use the ID.
  Sessions expire after six hours of inactivity. A trip accepts `source`,
  `destination`, `trip_type` (`round` or `oneway`), `travellers`,
  `start_date`, optional `budget`, and `end_date` for round trips.
  The response includes `session_id`, `answer`, `results`, `notices`,
  `budget`, and `outcome`. Results contain searches from the current request.
  A missing category means it was not searched. A null result means its
  search failed and no result was available.
- `POST /api/flights` accepts the same fields as `trip` in the chat request.
  Try Delhi (`DEL`) to Mumbai (`BOM`) with a future travel date.
  Apify prices the outbound and return separately. Each fare covers all travellers.
  Flight results from both endpoints use separate `outbound` and `return`
  sections. Both sections use `fare_type: one_way`; for a one-way trip,
  `return` is null. Each option includes a fare and flight segments with the
  carrier, flight number, and timings when available. Check `warnings` when a
  round-trip leg is empty.
- `POST /api/hotels` accepts `destination`, `check_in_date`, `check_out_date`,
  and optional `travellers` and `rooms`.
- `POST /api/restaurants` accepts `destination` and optional `radius_meters`
  and `limit`.
- `GET /api/me/plans` lists the signed-in account's saved itineraries.
  `POST /api/me/plans` saves a `destination` and an `itinerary` JSON object
  and returns the new record ID with HTTP 201.
- `GET /api/me/preferences` returns the signed-in account's preferences.
  `PUT /api/me/preferences` accepts a JSON object and replaces those preferences.

Send the bearer token on each `/api/me` request. Common statuses include 401
for missing or expired credentials, 404 for an unavailable chat session,
422 for validation errors, 429 for rate limits, and 503 for unavailable
dependencies. A chat can return HTTP 200 with `outcome: "partial"` or
`outcome: "error"`. Check both the HTTP status and the outcome.

The individual searches call travel providers directly without invoking
Bedrock. Flights include `airline_website` for mapped carriers such as
IndiGo. For itineraries with multiple carriers, use the website on each
segment. Hotels include `property_website` when the provider supplies a
property link. Use `search_link` when a website is missing. These website
links open the airline or property site for the traveller to book there.
Restaurants include a Maps link and a website when available.

In Swagger UI, create an account with **POST /api/auth/signup** if needed.
Call **POST /api/auth/login**, then paste the returned access
token into **Authorize**. Open **POST /api/flights → Try it out** and submit this example
with future travel dates. Check the **Response body** for
`outbound.options` and `return.options`.

```json
{
  "source": "Hyderabad",
  "destination": "Tirupati",
  "trip_type": "round",
  "travellers": 1,
  "start_date": "2027-04-10",
  "end_date": "2027-04-13"
}
```

## Cloud deployment on Render

[`render.yaml`](render.yaml) defines a public Nginx Docker web service, a
private FastAPI Docker service, managed PostgreSQL, and a Redis-compatible
Key Value instance. Both Docker services build from the same Dockerfiles
used by Compose. The frontend forwards API and readiness requests over
Render's private network. Only the Nginx service needs a public URL.

The Blueprint passes Render's published JSON Schema. A local Nginx smoke
test served the production React build and proxied health, Swagger, the
OpenAPI schema, cities, and a two-turn chat backed by a Bedrock stub and
local session storage. The container build and hosted smoke test remain
pending on a deployment environment.

1. In the [Render dashboard](https://dashboard.render.com/), create a Blueprint
   from the Git branch containing `render.yaml`. The Blueprint selects paid
   plans in Oregon. Review the service names, region, and charges before applying.
2. Supply the prompted AWS and search-provider credentials on the private API
   service. Enter the AWS region and a Bedrock model ID your identity can invoke.
   If the AWS credentials are temporary, also set `AWS_SESSION_TOKEN` on that
   service. Configure optional cost rates there as described below. Render
   injects the datastore URLs through private service references.
3. Wait for the frontend and backend to start. The API container applies the
   PostgreSQL schema during startup. Open the HTTPS URL of `travelbuddy-web`
   and verify the following checks before recording it above.

[Render Blueprint reference](https://render.com/docs/blueprint-spec) ·
[Render Docker guide](https://render.com/docs/docker)

### Cloud smoke test

1. From the public frontend URL, open `/health` and `/ready`. Both should
   return HTTP 200. The readiness checks should report the database accounts
   table, Redis, and provider configuration as `ok`. Open `/docs` to verify
   routing and Swagger.
2. Create and sign in to a disposable test account. Start a trip from
   Hyderabad to Goa using future dates. Verify the itinerary and whichever
   flight, hotel, and location results the providers return.
3. Ask about one of those results in the same conversation and compare its
   route, time, or price with the original option. Save the itinerary and
   confirm it appears in My Trips after signing out and signing back in.
4. Record the deployed revision, public URL, readiness status, and trip and
   follow-up screenshots. The live model and provider checks consume provider
   quota. Readiness checks alone only establish configuration and datastore
   connectivity.

## Sample requests and expected output

- **New trip.** “Plan a round trip from Hyderabad to Goa for 2 adults,
  departing 2027-04-10 and returning 2027-04-13. My budget is ₹30,000.”
  Expected output includes the route and dates, ranked outbound and return
  choices when available, hotels, places to visit, a day-by-day itinerary,
  and an estimated budget. Use future dates for live searches.
- **Follow-up in the same session.** “Can you suggest a cheaper hotel for
  those dates?” The answer should address the current trip and report any
  missing hotel prices or unavailable search results.
- **Hotel provider unavailable.** Available flight and destination results
  can still appear, accompanied by “Hotel information is temporarily
  unavailable.” The budget labels the known costs as a subtotal.

Provider results and model wording vary by request.

## Automated tests and AI evaluation

Local verification on 4 December 2026:

- **Backend:** 93 tests passed, including the deterministic evaluation cases.
  The live PostgreSQL and Redis integration cases were excluded from this run.
- **Chromium:** 3 fixture-based tests passed and 1 live account test was skipped.
  Playwright built and served the production frontend for the run.
- **AI evaluation:** The 20-case dataset checks travel scope, tool choice and
  arguments, budget accuracy, grounding, and follow-up answers. Reports
  distinguish scripted fixtures from live Bedrock responses and AWS access
  failures. See the [dataset](testing/evaluation_cases.json),
  [scripted report](testing/reports/evaluation-report.md), and
  [live Nova Lite report](testing/reports/evaluation-report-live-amazon.nova-lite-v1-0.md).

From the repository root:

```sh
python -m pip install -r testing/requirements.txt
python -m pytest -c testing/pytest.ini
python -m pytest -c testing/pytest.ini -m evaluation -q
python testing/generate_evaluation_report.py
npm --prefix frontend ci
npm --prefix frontend exec -- playwright install chromium
npm --prefix frontend run test:e2e
```

Run the suite against the model configured in `backend/.env` and write a
model-specific JSON and Markdown report:

```powershell
python testing/generate_evaluation_report.py --live
```

Use `--model-id` and `--region` for an explicit Bedrock target. Live runs
use the Bedrock Converse API and may incur charges. Travel-provider
results remain fixed for repeatable scoring, and the cases contain synthetic
traveller prompts. JSON reports include model answers, assertion failures,
token counts when returned by Bedrock, and per-case elapsed times.


Set `TRAVEL_TEST_DATABASE_URL` and `TRAVEL_TEST_REDIS_URL` to disposable
services for the integration tests. Without overrides, those tests read the
corresponding URLs from `backend/.env`. Missing URLs skip those tests.
To include the live browser account test, set `PLAYWRIGHT_LIVE_API=1` and run
FastAPI on port 8000 with a disposable initialized database, Redis, and
`CORS_ORIGINS=http://127.0.0.1:4173`. The
[GitHub Actions workflow](.github/workflows/backend-tests.yml) provisions
disposable PostgreSQL and Redis instances for this path.

CI reports backend line and branch coverage in the run summary and uploads
the XML report. Ruff and Biome lint Python and frontend code. The workflow
audits Python and npm dependencies, builds both Docker images, and scans the
local images with Grype. Python audit findings fail the job. The npm and
image jobs fail on high or critical findings. Audit and image scan reports
are available as workflow artifacts.

## Load testing results

The [load-test report](LOAD_TEST_RESULTS.md) covers 3,368 local chat requests
across seven stages from 1 to 64 concurrent users. It includes setup, response
times, failure rates, throughput, resource use, and the same-session check.

- At 8 users, all 344 requests succeeded at 67.9 successful chats/s and 134.3 ms p95.
- At 12 users, 62.88% of requests returned an application error while successful
  throughput leveled off at 70.9 chats/s. Backend CPU peaked at 98.8% of one
  logical core.
- At 64 users, successful-response p95 reached 3.27 s and sampled memory reached 92 MiB.
- All 30 ordinary same-session bursts preserved history. A controlled
  two-request overlap lost one user message even though both responses succeeded.

This baseline uses one FastAPI worker, a Bedrock stub, and local session state.
To rerun it, use `python testing/load_test.py --seconds 5 --output load-test-results.json`.

## Request telemetry

The backend writes structured telemetry to stdout. Use `request_id` to correlate
`request_completed`, `api_call`, `tool_call`, and `cache_lookup` events.
The HTTP summary includes the route template, method, status, and backend
wall-clock duration through response send. Provider retries count as separate
attempts. Tool events time executed searches and budget calculations.

Set the Bedrock token prices and each travel provider's estimated average cost
per outbound attempt in `backend/.env`, using the names in `backend/.env.example`.
Use rates for your model, region, and provider plans. Use an explicit zero for
free usage. The provider estimate applies the configured rate to every outbound
attempt, including failed attempts. It is an estimate of spend, and actual
billing can vary by provider, result, or retry. The Bedrock subtotal
(`estimated_cost_usd`) uses reported input and output tokens. The combined
`estimated_request_cost_usd` includes all available estimates. Check
`cost_estimate_complete` before treating it as the full estimate. A missing rate
or missing model usage makes the estimate incomplete. A request with no known
costs and incomplete data reports `null`. Separate model cache pricing is
outside this estimate.

For monitoring across requests, collect stdout and aggregate these events over
the same time window:

- HTTP failure rate: count `request_completed` events with `http_failed: true`
  divided by all HTTP summaries. These include 4xx and 5xx statuses. Filter by
  status code for a server-only error rate.
- Provider failure rate: count `api_call` events with `outcome: error` divided by
  all `api_call` events for the same service.
- Search cache rates: count `cache_lookup` hits or misses divided by all lookups
  for the same operation. Lookup errors have their own outcome and are included
  in the denominator. A cache hit avoids the provider attempts for that lookup.
- Response and tool latency: calculate percentiles of `duration_ms` grouped by
  HTTP route or tool name, respectively.

The events omit prompts, answers, session IDs, tool arguments, provider URLs,
credentials, and raw exception messages.

## Known limitations

- The planner targets trips within India. Free-text clarification and
  itinerary timing rely on Bedrock. Python does basic validation and does
  not independently verify that every activity fits the flight schedule.
- Flight availability and prices can change. The provider may return fewer
  than five choices per leg. Complete the booking with the provider.
- If city lookup fails, enter the three-letter IATA airport code. Check
  restaurant opening hours with the venue before visiting.
- Food, local transport, and miscellaneous costs are estimates. Missing
  fares or hotel prices can prevent a full budget comparison.
- Saved search details cover the latest chat search of each type in the same
  session. Standalone search endpoints return results directly. Local
  memory mode retains history and search results until expiry or restart.
- Concurrent requests in the same session can overwrite history because a
  chat append reads and rewrites the whole message list. The load-test harness
  reproduces a lost update. Send follow-ups after the preceding request completes.
- My Trips displays the itineraries saved from Chat Planner by the signed-in account.

## Implementation and attribution

Project-specific code includes the Python Bedrock tool
loop, provider adapters, flight and hotel ranking, budget calculation,
Redis session logic, telemetry, React components, and mocked tests.

The project uses React, Vite, Boto3/Botocore, Requests,
airportsdata, redis-py, pytest, and GitHub Actions. The
React app uses a React/Vite starter structure. The provider APIs and
frontend image sources are listed under [Integrations](#integrations).
Codex assisted with code changes, testing, and documentation in this
workspace. Earlier examples, template sources, and other AI assistant
usage are unverified.
