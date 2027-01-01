# Ringwell

A configurable voice AI receptionist for any business that takes appointments. Each business is described in a config file, so adding one should need no code changes.

**Status: early development.** The project structure, tooling, three demo businesses, the availability search, customer identity checks, booking, rescheduling and cancelling, the choice of language model, the instructions for the AI, and its tools for looking things up, changing bookings and asking for a person, and a saved record of each call are in place. There is no way to talk to it yet. The receptionist is not built yet.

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

## Checks

Start PostgreSQL first, then run these from `backend/`:

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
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
| `database/init/` | SQL that creates the database roles and databases |
| `docker-compose.yml` | Local PostgreSQL |
| `docs/` | Project guide |
| `.env.example` | Names of the settings the project will need |
