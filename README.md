# Ringwell

A configurable voice AI receptionist for any business that takes appointments. Each business is described in a config file, so adding one should need no code changes.

**Status: early development.** You can book, move and cancel by text with three demo businesses, in a terminal. You can also talk to them on a web page. The dashboard is not built yet.

See the [project guide](docs/PROJECT_GUIDE.md) for the design, the decisions behind it and what is planned.

## Setup

You need [uv](https://docs.astral.sh/uv/), git and Docker. uv installs Python 3.13 if you do not have it.

1. Copy `.env.example` to `.env`:

   ```bash
   cp .env.example .env
   ```

2. In `.env`, fill in the three `DB_` passwords with different values. Use letters and numbers. Setup and tests need no API keys.

3. Start PostgreSQL from the repo root:

   ```bash
   docker compose up -d --wait
   ```

4. Install the Python packages:

   ```bash
   cd backend
   uv sync
   ```

5. Create the database tables. Run this again after pulling new migrations:

   ```bash
   uv run alembic upgrade head
   ```

6. Load the businesses. Run this again after changing a config file:

   ```bash
   uv run python -m ringwell.db.sync ../businesses
   ```

   A business with no file in the folder is deactivated, so always pass the whole folder.

PostgreSQL uses port 5433, so it does not clash with one already on 5432. Set `DB_PORT` in `.env` to use another port.

**Changing a database password:** the passwords are saved when the database is first created. To change them, edit `.env`, then run `docker compose down --volumes` and start PostgreSQL again. This deletes all local Ringwell data.

## Talk to a business

Put a `GOOGLE_API_KEY` in `.env` first, or a `GROQ_API_KEY` with `LLM_PROVIDER=groq`. Then run this from `backend/`:

```bash
uv run python -m ringwell.chat juniper-salon
```

The other demo businesses are `copper-fig` and `ninefold-repair`. Type `quit` to stop. Chats and bookings are saved in the local database. Use made-up details only, because Google uses free-tier messages to improve its products.

## Talk by voice

This uses your computer's microphone and needs no LiveKit account. Wear headphones so the agent does not hear itself.

1. Create a free [AssemblyAI](https://www.assemblyai.com) account and put its key in `.env` as `ASSEMBLYAI_API_KEY`. You also need the language model key from above.
2. In `.env`, set `VOICE_CONSOLE_BUSINESS=juniper-salon`, or another business.
3. From `backend/`, run:

   ```bash
   uv run python -m ringwell.voice console
   ```

4. Press Ctrl-C to hang up. Listening is charged for as long as the connection is open.

Use made-up details only. Free AssemblyAI accounts cannot opt out of their audio being used for training.

## Talk on the web page

You also need [Node.js](https://nodejs.org) 24.15 or newer and [pnpm](https://pnpm.io). The AssemblyAI and language model keys from above are needed too.

1. Create a free [LiveKit Cloud](https://cloud.livekit.io) project and put its URL, key and secret in `.env`. Use the copy button for the secret, because the page shows dots instead.
2. From `backend/`, start the voice agent:

   ```bash
   uv run python -m ringwell.voice start
   ```

3. In a second terminal, start the API on `http://127.0.0.1:8010`:

   ```bash
   uv run python -m ringwell.api
   ```

4. In a third terminal, start the web page from `frontend/`:

   ```bash
   pnpm install
   ```

   ```bash
   pnpm dev
   ```

5. Open `http://localhost:3000`. Use this exact address, because the API refuses other pages. The transcript appears as you talk.

Each visitor can make 5 calls an hour and the demo allows 30 a day. The `CALL_` settings in `.env` change these limits.

To use other addresses, set `WEB_ORIGIN` in `.env` to the page's address, and `NEXT_PUBLIC_API_URL` in `frontend/.env.local` to the API's. Never put a key in a `NEXT_PUBLIC_` setting, because anyone can read it.

## Checks

Start PostgreSQL first, then run these from `backend/`:

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

And these from `frontend/`:

```bash
pnpm test
pnpm lint
pnpm typecheck
pnpm build
```

## Check a business config

From `backend/`:

```bash
uv run python -m ringwell.config ../businesses/juniper-salon.yaml
```

It prints every problem with its location, or confirms that the file is valid. The [project guide](docs/PROJECT_GUIDE.md#6-config-system) describes the format.

## Layout

| Path | Contents |
|---|---|
| `businesses/` | One config file for each business |
| `backend/ringwell/` | Python package |
| `backend/migrations/` | Database changes, in order |
| `backend/tests/` | Tests |
| `frontend/` | The web app and its tests |
| `database/init/` | SQL that creates the database roles and databases |
| `docker-compose.yml` | Local PostgreSQL |
| `docs/` | Project guide |
| `.env.example` | Names of the settings the project will need |
