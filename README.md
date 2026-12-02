# TravelBuddy

TravelBuddy is a travel planner for trips within India. The Python agent
searches for flights, hotels, restaurants, and attractions, then
uses Amazon Bedrock to draft an itinerary and explain a Python-calculated
budget. After signing in, travellers can send trip requests and follow-ups
through the React app. FastAPI protects access to each chat session. Search
results appear in the Flights, Hotels, Restaurants, and Places to Visit tabs.
Place cards link to Maps and let travellers ask the assistant about a
specific attraction.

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

Use `docker compose ps` to check service health and `docker compose logs backend` to diagnose startup failures. Use `docker compose down` to stop the stack. Named volumes retain PostgreSQL accounts and saved trips, and Redis session and cache data, across restarts. The PostgreSQL image uses the initial password when it creates the volume. Rotate an existing database user's password in PostgreSQL before updating the root file.

## Architecture

The React app in `frontend/` sends the trip form and chat messages to
`POST /api/chat`. FastAPI in `backend/` also exposes direct flight, hotel,
and restaurant endpoints for testing or use by other clients.

```mermaid
flowchart LR
    UI["React + Vite"] -->|"Trip form and chat"| Chat["FastAPI /api/chat"]
    Direct["Swagger UI or API client"] --> API["FastAPI direct search routes"]
    Chat --> Agent["agent.py"]
    Agent <-->|"Converse and tool selection"| Bedrock["Amazon Bedrock"]
    Agent <-->|"Session history and latest results"| Redis["Redis"]
    Agent -->|"Concurrent searches in each tool batch"| Tools["tools.py"]
    API --> Tools
    Tools --> Apify["Apify · domestic flights"]
    Tools --> SerpApi["SerpApi · hotels"]
    Tools --> Geoapify["Geoapify · restaurants and attractions"]
    Tools --> Airports["airportsdata · Indian airport lookup"]
    Chat --> FlightView["flight_view.py"]
    API --> FlightView
```

- `backend/main.py` validates requests, loads backend configuration, and
  serves the API.
- `backend/auth.py` manages sign-up, sign-in, bearer tokens, rate limits, and
  chat session ownership. PostgreSQL stores salted password hashes.
- `backend/agent.py` coordinates Bedrock, travel searches, and budget estimates.
  `backend/prompt.py` defines the agent's instructions.
- `backend/tools.py` calls the providers and normalizes their results.
  `backend/tool_arguments.py` defines the argument schemas used by Bedrock
  and enforced by the dispatcher before it calls a provider.
  `backend/flight_view.py` formats flight results for the API and Flights tab.
- `backend/memory.py` stores session history and results in Redis.
  `backend/log.py` records request and provider events.
- `frontend/src/services/chatService.js` sends requests to FastAPI.
  `frontend/src/App.jsx` manages trip and chat state, and
  `frontend/src/components/ResultsPanel.jsx` renders the result tabs.

## Agent workflow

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

## API endpoints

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

## Deployment

### Offline agent evaluations

The deterministic evaluation harness reads
[`testing/evaluation_cases.json`](testing/evaluation_cases.json), replays each
scenario with scripted Bedrock and provider responses, and checks tool
selection, arguments, grounding, budgets, and follow-ups without network or
paid API calls.

Run the evaluation cases with:

```powershell
python -m pytest testing -m evaluation -q
python testing/generate_evaluation_report.py
```

The second command writes JSON and Markdown reports to `testing/reports/`.

- **Python backend.** With the repository root as the Render service root,
  install `backend/requirements.txt` and start with
  `python -m uvicorn main:app --app-dir backend --host 0.0.0.0 --port "$PORT"`.
  Configure the provider keys, AWS credentials, `AWS_REGION`,
  `BEDROCK_MODEL_ID`, `REDIS_URL`, and `CORS_ORIGINS` on the backend.
  Set `TRAVEL_AUTH_STORE=redis` and configure `DATABASE_URL`. Run the database migration before deployment.
  Serve the frontend and API over HTTPS.
  Open `/docs` on that deployed backend and try `POST /api/flights` with
  `source` set to `DEL`, `destination` set to `BOM`, `trip_type` set to
  `oneway`, `travellers` set to `1`, and a future `start_date`.
  A successful search lists fares under `outbound.options`. Each authenticated
  account can make 10 chat requests and 30 standalone search requests per
  minute by default. Set `TRAVEL_CHAT_RATE_LIMIT` and `TRAVEL_SEARCH_RATE_LIMIT`
  to change these limits. A rate-limited request returns HTTP 429 with a
  `Retry-After` header.
- **React app.** Set `VITE_API_BASE_URL` to the deployed API origin, run
  `npm ci` and `npm run build` in `frontend/`, then publish `frontend/dist/`
  to a static host. Include the frontend origin in the backend's `CORS_ORIGINS`.

### Deployed smoke test

1. Open `/health` and `/ready` on the deployed API origin. Both should return
   HTTP 200, and `/ready` should report Redis as `ok` on a Redis deployment.
2. Open the deployed frontend, create a test account, and sign in.
3. Plan a round trip from Hyderabad to Goa using future dates. Verify the
   chat response and check that the results include flight times and hotel
   prices. Record one return flight and the total stay price of one hotel.
4. In the same session, ask about those exact options. Compare the answer
   with the original results. Sign out and confirm the sign-in page returns.
5. Record the deployed revision and URLs, readiness output, and screenshots
   of the trip and follow-up. Keep sign-in details out of the screenshots.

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

## Testing and development

### Backend tests

Run these commands from the repository root:

```powershell
python -m pip install -r testing/requirements.txt
python -m pytest -c testing/pytest.ini
```

- `test_agent.py` covers Bedrock tool calls, prompt-injection scenarios,
  follow-up context, and recovery from service errors.
- `test_api.py` covers HTTP responses, sign-up and sign-in, session ownership,
  rate limits, and readiness checks.
- `test_tools.py` covers argument validation, provider response parsing, and
  budget calculations.
- `conftest.py` supplies shared fixtures and blocks unexpected network requests.
  Pytest loads it automatically.

The tests simulate external services and use no paid provider calls. The
[GitHub Actions workflow](.github/workflows/backend-tests.yml) runs this
backend suite on pushes and pull requests with Python 3.12. From the
repository root, run `npm --prefix frontend run build` to check the
frontend production build separately.

### AI evaluation

[`testing/evaluation_cases.json`](testing/evaluation_cases.json) contains
eight evaluation cases for tool selection, budget accuracy, hallucinations,
and follow-up accuracy. Run the regular pytest suite first. Evaluate a real
Bedrock model before deploying a model or prompt change and after changes
to tool schemas, budgeting, or session memory.

For a repeatable evaluation, give each case its own session. Replace
`{departure}` with a future date and `{return_date}` with two days after it.
Seed any `history` and `saved_results` for that session. When the model calls
a tool, feed the supplied `tool_results` back through the agent. A null tool
result represents an unavailable provider. Mock provider responses for
tool-selection cases as well and record the model's actual calls. Pass
`budget_inputs` directly to the agent when present.

Compare tool names and arguments to the expected values, compare numeric
budget fields exactly, and review answers against the stated facts.
`flight_total` and `hotel_total` refer to `budget.flight.total` and
`budget.hotel.total`. Mark a case as passed only when all of its checks
pass. Report passed cases out of total for each metric and record the
Bedrock model ID and code revision. The JSON is a dataset for manual
review or an evaluation harness. Pytest does not run the live model evaluations.

## Request telemetry

The backend writes one JSON record per event to stdout. Use the generated
`request_id` to correlate provider attempts, tool calls, and the request summary.
The summary records wall-clock duration, Bedrock attempts (including retries),
reported tokens, and operation counts and failure rates by service. Empty
searches have their own outcome. Redis events time each memory operation,
which can include multiple Redis commands.

The cost estimate covers reported input and output tokens at the configured
rates. `llm_usage_responses` counts attempts that reported usage. The estimate
excludes attempts without usage, provider fees, and separate cache pricing.

For production trends, collect stdout and aggregate `request_completed` by
outcome and `api_call` by service and error code. Calculate failure rates as
failed calls divided by total calls over the same time window. Application
events omit prompts, answers, session IDs, tool arguments, provider URLs,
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
