# Krikbuzz Live 🏏

A mobile-first, always-live cricket match centre built with React + Vite, FastAPI, SQLite/PostgreSQL-ready SQLAlchemy, HS256 JWT authentication, PBKDF2 password hashing, WebSockets and optional Groq AI.

## What is included

- **Live demo match** `demo`, with an automatic delivery approximately every 3 seconds.
- **Two-innings T20 simulation**: India bats first for up to 20 overs or 10 wickets; Australia chases India's stored total, with an automatic result and a fresh persisted demo cycle after the match.
- **Sequenced ball feed** persisted in the database and replayed on WebSocket reconnect using `since=<last_seq>`.
- **Scorecard** with runs, wickets, legal overs and current run rate.
- **Fan accounts** with JWT bearer authentication. Public signup always creates a `fan` role.
- **Predictions**: one per fan per innings/over, locked once the first ball of that over is stored; 10 points for the exact runs bucket and 3 for an adjacent bucket after the sixth legal ball.
- **Leaderboard** calculated from scored predictions.
- **Realtime fan chat**, 5 messages per 10 seconds per user, plus AI moderation when Groq is configured and a local fallback guard.
- **Ask the match**: deterministic answers for supported stored facts; refuses unsupported questions rather than inventing statistics. Optional LLM answers are constrained by a compact facts block.
- **AI commentary** generated asynchronously from delivery fields only. It never blocks ball persistence or fan-out. Without an API key, a deterministic fallback line is used.
- Pytest starter contract tests and environment-based configuration.

## Project layout

```text
krikbuzz-live/
├── backend/
│   ├── app/                 # FastAPI API, models, auth, simulator, AI and WebSocket hub
│   ├── tests/
│   ├── requirements.txt
│   └── .env.example
├── frontend/
│   ├── src/App.jsx          # Responsive match-centre UI
│   ├── src/styles.css
│   └── package.json
├── docker-compose.yml
└── README.md
```

## Run locally (recommended)

Requirements: Python 3.11+, Node.js 20+, npm.

### 1. Start the API

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # optional; export values in your shell or use your preferred dotenv loader
uvicorn app.main:app --reload --port 8000
```

The API creates the `demo` match and starts the simulator on startup. SQLite database `backend/krikbuzz.db` is created automatically. `.env` is shown as a configuration template; export environment variables before running (FastAPI does not automatically load `.env`).

### 2. Start the web client

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The frontend defaults to `http://localhost:8000`.

### 3. Optional Groq AI

Set `GROQ_API_KEY` in the backend process environment. Optional `GROQ_MODEL` defaults to `llama-3.1-8b-instant`. If no key is set or the provider is unavailable, commentary and moderation use local fallback behaviour; Ask the match still answers supported stored-data questions and refuses unsupported ones.

### 4. Provision an admin

Set both `ADMIN_EMAIL` and `ADMIN_PASSWORD` before the first API startup. The backend creates that account with role `admin` once. Public signup cannot create admins. The admin-only route is:

```http
POST /api/matches/demo/simulate
Authorization: Bearer <admin-token>
```

## API contract

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| GET | `/api/health` | No | Health check |
| POST | `/api/auth/signup` | No | Create fan account |
| POST | `/api/auth/login` | No | Login and return JWT |
| GET | `/api/matches` | No | List matches |
| GET | `/api/matches/{id}/balls?since=0` | No | Ordered ball replay |
| GET | `/api/matches/{id}/scorecard` | No | Current aggregate score |
| WS | `/ws?matchId=demo&since=0` | No | Ball, commentary and chat events |
| POST | `/api/matches/{id}/predictions` | Fan | Submit one prediction per over |
| GET | `/api/matches/{id}/leaderboard` | No | Prediction standings |
| GET | `/api/matches/{id}/chat` | No | Recent chat history |
| POST | `/api/matches/{id}/chat` | Fan | Send moderated chat message |
| POST | `/api/matches/{id}/ask` | Fan | Ask a match question |
| POST | `/api/matches/{id}/simulate` | Admin | Force one demo delivery |

Every WebSocket ball event has `{ "type":"ball", "seq": <increasing integer>, ... }` and includes the scorecard derived from persisted deliveries. Reconnect with the last processed `seq`; the server replays all later stored balls in ascending order, sends the current match state, then registers the socket for live events. `innings`, `match_complete`, and `match_reset` events announce innings transitions, results, and the next demo cycle. Commentary updates and chat events have their own `type` values.

The scorecard keeps `runs`, `wickets`, `overs`, and `run_rate` for the active innings, and adds both team totals and batting statuses under `teams.india` and `teams.australia`. In Australia's innings it also includes `target` and `runs_required`. Demo cycles use `demo`, `demo-2`, and subsequent match IDs; previous cycles and their ball-by-ball records remain available through the existing match endpoints.

## Tests

```bash
cd backend
pytest -q
```

The tests check health, signup, match listing, ball replay, prediction validation, and simulator innings/overs/chase transitions. Add tests for race conditions, duplicate prediction conflicts, moderation, rate limiting and 50-client fan-out before production submission.

## Important engineering notes / known limitations

1. **Single-process WebSocket hub**: the current implementation is designed for a single API instance. For multi-instance deployment, add Redis Pub/Sub and publish each persisted ball to a match channel; each API instance subscribes and forwards to its local sockets. Do not run multiple independent simulators.
2. **SQLite**: suitable for local demo. Use PostgreSQL for concurrent public traffic. Configure `DATABASE_URL` and install the matching PostgreSQL driver (`psycopg[binary]`).
3. **Rate limiting**: chat rate-limit state is in process memory. Move it to Redis for multiple instances.
4. **Admin bootstrap**: use a unique long password and a strong `JWT_SECRET`; never commit real credentials or API keys.
5. **Simulator**: it is a synthetic demo, not a real cricket data feed. It produces fictional delivery events and player names for demonstration only.
6. **AI moderation**: LLM moderation is best-effort and not a substitute for a production safety pipeline. Add audit logs, stronger policy checks and human escalation for public deployment.
7. **Prediction timing**: a prediction is accepted only while no ball for the requested over exists. This server-side check is serialized against delivery insertion by a shared async lock, plus the unique database constraint prevents duplicate entries. For multiple API instances, use a distributed lock/transaction strategy.

## Walkthrough talking points

- **Reconnect**: client remembers its highest processed sequence and reconnects with `since`. Server queries `seq > since` ordered ascending, sends replay while holding the same hub lock used for publishing, then registers the socket. This avoids a replay-to-live gap in a single process.
- **Grounded Q&A**: supported statistical questions are answered from aggregates computed from persisted deliveries. Unknown questions return an explicit refusal. The optional model only receives a facts summary and a strict instruction to refuse unsupported facts.
- **At 100,000 fans**: one process and SQLite will be the first constraints. Move to PostgreSQL, Redis Pub/Sub, multiple stateless API/WebSocket instances, a dedicated simulator/worker, connection-aware load balancing, metrics, backpressure and possibly managed WebSocket infrastructure. Fan-out and per-socket serialization are the immediate pressure points.

## Before submission

- Run tests and build the frontend (`npm run build`).
- Configure a real `JWT_SECRET` and optional Groq key.
- Deploy backend and frontend separately; set `VITE_API_URL` at frontend build time and `CORS_ORIGINS` on backend.
- Verify the deployed `/api/health`, sign-up/login, WebSocket replay, predictions, chat moderation and admin-only simulate route.
- Record a short demo showing a delivery arriving, a reconnect/replay, a prediction and leaderboard, chat and Ask the match.

## Bonus features

### Installable PWA and offline scorecard

The frontend includes `public/manifest.webmanifest` and `public/sw.js`. The service worker caches the application shell and the latest successful `/api/matches/demo/scorecard` response. On a network outage the scorecard request can fall back to the cached response. Install the app from the browser menu after deploying on HTTPS (localhost is also treated as a secure context for development).

### Voice “Ask the match”

Use the **Voice** button in the Ask the match panel. It uses the browser Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`) to capture an English (India) question, submits it to the existing grounded `/ask` endpoint, and reads the answer aloud with speech synthesis. Browser support varies; Chrome/Edge generally provide the best support. Sign in is required because the ask endpoint is authenticated.

### Wicket push notifications

Sign in and choose **Enable wicket alerts**. The browser asks permission and registers a Web Push subscription. The backend sends a push notification when the simulator records a wicket. Web Push requires HTTPS in production (localhost works for development) and VAPID keys configured in the backend environment:

```bash
pip install pywebpush
```

Set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_CLAIM_EMAIL` in the backend environment. Generate a VAPID key pair using a trusted VAPID key generator or the `py_vapid` package, and expose the public key only. Without VAPID keys the app will show “Push setup needed” and will not claim push is enabled. Push subscriptions are stored in the database; expired subscriptions are removed when the push service rejects them.

The PWA shell and last scorecard are available offline; live WebSocket updates, chat, predictions, AI Q&A and new push events naturally require a network connection.
