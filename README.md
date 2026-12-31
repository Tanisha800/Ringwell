# Ringwell

A configurable voice AI receptionist for any business that takes appointments. Each business is described in a config file, so adding one should need no code changes.

**Status: early development.** The project structure and tooling are in place. The receptionist is not built yet.

See the [project guide](docs/PROJECT_GUIDE.md) for the design, the decisions behind it and what is planned.

## Setup

You need [uv](https://docs.astral.sh/uv/) and git. uv installs Python 3.13 if you do not have it.

```bash
cd backend
uv sync
```

No API keys are needed yet.

## Checks

Run these from `backend/`:

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

## Layout

| Path | Contents |
|---|---|
| `backend/ringwell/` | Python package |
| `backend/tests/` | Tests |
| `docs/` | Project guide |
| `.env.example` | Names of the settings the project will need |
