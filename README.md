# VoiceCare AI

A clinic assistant that books doctor appointments and checks health insurance by voice or text,
with an admin dashboard and a patient portal.

## What it does

- **AI booking agent.** A tool-calling LLM on Groq works through six tools: `lookup_patient`,
  `get_doctors`, `get_available_slots`, `book_appointment`, `check_insurance`, `get_appointments`.
  Speech-to-text is Whisper on Groq; replies are spoken with the browser's built-in voice.
- **Admin dashboard.** Patients, appointments, insurance, registration requests, and the agent.
- **Patient portal.** A patient sees and manages only their own appointments and insurance.
- **Login.** JWT tokens, with admin and patient roles enforced on every API route.

### How the agent and the "Parallel Agents" panel work

There is one agent. On each message the model decides which tools to call, the backend runs them
one after another, and the model writes the reply from the results. The backend returns the list
of tools it actually ran, and the panel on screen groups them into three cards:

| Card | Tools |
| --- | --- |
| Insurance Agent | `check_insurance`, `lookup_patient` |
| Provider Agent | `get_doctors`, `get_available_slots` |
| Booking Agent | `book_appointment`, `get_appointments` |

A card lights up only when one of its tools ran, and its log line is that tool's real result.

## Tech stack

| Part | Uses |
| --- | --- |
| Backend | Python, FastAPI, Uvicorn, SQLAlchemy (async), Pydantic |
| Database | PostgreSQL in production (asyncpg), SQLite for local development (aiosqlite) |
| AI | Groq API: `openai/gpt-oss-120b` for chat and tools, `whisper-large-v3` for speech-to-text |
| Frontend | React, Vite, React Router, Axios, plain CSS |
| Deployment | Azure VM, Nginx reverse proxy, Let's Encrypt HTTPS, systemd |

## Project layout

```
.
├── Backend/
│   ├── main.py               # app, CORS, routers
│   ├── config.py             # every setting, read from .env
│   ├── database/db.py        # engine and sessions
│   ├── models/               # patient, doctor, appointment, insurance
│   ├── schemas/              # request and response shapes
│   ├── routers/              # auth, patients, doctors, appointments, insurance, patient_portal, voice
│   ├── services/
│   │   ├── security.py       # password hashing, JWT, permission checks
│   │   ├── booking.py        # slot rules and the single booking path
│   │   ├── insurance.py      # adding and validating policies
│   │   ├── voice_agent.py    # the agent, its tools and prompts
│   │   └── seed_data.py      # demo doctors and patients
│   └── tests/                # pytest suite (no Groq key needed)
├── src/                      # React app
├── deploy/                   # Nginx site and systemd unit for the server
├── DEPLOY_AZURE.md           # step-by-step deployment guide
├── index.html, vite.config.js, package.json
```

## Run it locally

Backend (Python 3.10 or newer; tested on 3.12 and 3.13):

```bash
cd Backend
python -m venv venv
venv\Scripts\activate            # Windows.  macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env           # macOS/Linux: cp .env.example .env    then add your GROQ_API_KEY
python -m services.seed_data     # demo doctors and patients
uvicorn main:app --reload --port 8000
```

Frontend (Node 22 or newer), in a second terminal from the project root:

```bash
npm install
npm run dev                      # http://localhost:5173, /api is forwarded to port 8000
```

Demo logins after seeding: `admin@voicecare.com` / `admin123` (development default),
`rahul@email.com` / `rahul123`, `anita@email.com` / `anita123`, `vikram@email.com` / `vikram123`.

## Settings

All settings live in `Backend/.env`; `Backend/.env.example` documents each one. The ones that matter:

| Variable | Purpose |
| --- | --- |
| `ENV` | `production` makes the app refuse to start without a secret key, admin password and Groq key |
| `DATABASE_URL` | SQLite file by default, `postgresql+asyncpg://...` on the server |
| `SECRET_KEY` | Signs login tokens |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | The admin login |
| `GROQ_API_KEY`, `GROQ_CHAT_MODEL` | Groq access and the chat model (change the model here if Groq retires it) |
| `REQUIRE_ADMIN_APPROVAL` | `true` makes new registrations wait on the admin Requests page |

## Tests

```bash
cd Backend
pip install -r requirements-dev.txt
pytest
```

The suite covers login and permissions, booking rules, insurance, the admin Requests endpoints and
the agent's tool loop. Groq is replaced by a scripted stand-in, so no key or network is needed.
To run it against PostgreSQL, set `TEST_DATABASE_URL` to an empty database.

## Booking rules

Every booking, from the admin screen, the patient portal or the agent, goes through
`services/booking.py`:

- the date cannot be in the past, and today's slots that have already passed are not offered;
- the doctor must work that weekday and have that slot;
- a slot holds one live appointment, enforced by a unique index in the database as well;
- a booking made in the portal starts as *pending* until the patient approves it; one made by the
  agent is *confirmed* because the agent confirms the details in conversation first.

## Deployment

See [DEPLOY_AZURE.md](DEPLOY_AZURE.md) for the full Azure VM + Hostinger domain walkthrough.
