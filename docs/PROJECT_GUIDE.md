# Ringwell project guide

**Status on 2027-01-02: you can book, move and cancel by text with all three demo businesses, in a terminal. The voice agent works with a microphone: one real call of 2 minutes 41 seconds ended in a booking. A web page can start a call through LiveKit Cloud. In one test call from it, a recorded question got a correct spoken answer, and both appeared in the live transcript. In another test call through LiveKit Cloud, a scripted caller interrupted the read-back, heard it again and then booked. The dashboard and the evaluation are not built yet.** Anything marked "Planned" is a design, not a working feature. This guide changes in the same commit as the code it describes.

## 1. Summary

**Problem.** Small businesses that run on appointments miss calls when staff are busy. Building a separate phone assistant for each kind of business is slow and repetitive.

**Users.**
- Callers who want to book, change or cancel an appointment, or ask a question
- Business staff who follow up on callback requests
- An admin who reviews calls

**30-second summary.** Ringwell is a voice AI receptionist. A caller picks a business on a web page and talks to it. One codebase serves every business, and all business details live in a config file. The database, not the AI, prevents double-booking and keeps each business's data separate. *(Planned)*

**What exists now:**

| Path | Contents |
|---|---|
| `businesses/` | Config files for three fictional businesses |
| `backend/ringwell/` | Python package. It holds the version number and settings so far |
| `backend/ringwell/settings.py` | Reads all settings from `.env` and checks them |
| `backend/ringwell/llm.py` | Creates the chosen language model |
| `backend/ringwell/agent/prompt.py` | Writes the greeting and the agent's instructions from a config |
| `backend/ringwell/agent/tools.py` | The tools that look things up, and the parts shared by every tool |
| `backend/ringwell/agent/write_tools.py` | The tools that book, move and cancel |
| `backend/ringwell/agent/read_back.py` | Writes the sentences a caller must agree to before a change |
| `backend/ringwell/chat.py` | Text chat in the terminal |
| `backend/ringwell/voice.py` | Starts the voice agent, and handles each call from start to end |
| `backend/ringwell/api.py` | The web API. It gives a browser what it needs to join one call |
| `backend/ringwell/services/call_limits.py` | Limits how many voice calls can be made |
| `backend/ringwell/agent/voice_call.py` | Settings for a spoken conversation, and what to say when the LLM fails |
| `backend/ringwell/speech.py` | Creates the speech services. The only file with speech provider code |
| `backend/ringwell/agent/receptionist.py` | The agent, with its instructions and seven tools |
| `backend/ringwell/agent/text_chat.py` | Runs one text conversation |
| `backend/ringwell/agent/call_session.py` | One call from start to end, and what the tools share during it |
| `backend/ringwell/agent/recorder.py` | Saves what was said and which tools ran |
| `backend/ringwell/services/call_log.py` | Saves the start, end and outcome of a call |
| `backend/ringwell/agent/human_tool.py` | The tool that asks for a person, and the emergency stop |
| `backend/ringwell/services/handoff.py` | Saves callback requests |
| `backend/ringwell/agent/wording.py` | Writes dates, times and prices in words |
| `backend/ringwell/config/` | Business config format, file loader and command-line check |
| `backend/ringwell/db/models.py` | Database tables |
| `backend/ringwell/db/session.py` | Database access tied to one business |
| `backend/ringwell/db/sync.py` | Copies the config files into the database |
| `backend/ringwell/services/availability.py` | Finds open slots |
| `backend/ringwell/services/customers.py` | Matches callers to customers and checks identity |
| `backend/ringwell/services/bookings.py` | Prepares and confirms new bookings |
| `backend/ringwell/services/booking_changes.py` | Finds, moves and cancels a verified caller's bookings |
| `backend/ringwell/services/pending.py` | The shared confirmation step |
| `backend/ringwell/services/slots.py` | Finds and claims one exact slot |
| `backend/ringwell/services/booking_fields.py` | Checks answers to the business's extra questions |
| `backend/ringwell/services/call.py` | What the server remembers about one call |
| `backend/ringwell/services/context.py` | Loads the business, its config and the current time |
| `backend/ringwell/services/errors.py` | Problems that can be explained to a caller |
| `backend/migrations/` | Database changes, in order |
| `docker-compose.yml` | Runs PostgreSQL locally |
| `database/init/01_roles_and_databases.sql` | Creates the two database roles and two databases |
| `backend/tests/test_database_roles.py` | Checks what the app role can and cannot do |
| `backend/tests/fake_llm.py` | A scripted language model for tests |
| `backend/tests/test_llm.py` | Checks the choice of model, and the scripted one |
| `backend/tests/test_prompt.py` | Checks the greeting and instructions for every business |
| `backend/tests/test_read_tools.py` | Checks the tools that look things up |
| `backend/tests/test_write_tools.py` | Checks that nothing changes without a read-back and a reply |
| `backend/tests/test_read_back.py` | Checks that read-backs contain every detail |
| `backend/tests/test_human_tool.py` | Checks callback requests and the emergency stop |
| `backend/tests/test_call_log.py` | Checks what is saved about each call |
| `backend/tests/test_text_chat.py` | Runs whole conversations for all three businesses with a scripted model |
| `backend/tests/test_voice.py` | Runs spoken conversations, and checks the speech providers and clean endings |
| `backend/tests/fake_speech.py` | Scripted listening and speaking for tests |
| `backend/tests/test_api.py` | Checks what a browser is given, and what it is refused |
| `backend/tests/test_call_limits.py` | Checks each call limit, and that a pass works once |
| `backend/tests/test_settings.py` | Checks required settings and hidden passwords |
| `backend/tests/test_config.py` | Checks that bad configs are rejected with clear messages |
| `backend/tests/test_demo_businesses.py` | Checks the three business files, and that the code mentions none of them |
| `backend/tests/test_core_tables.py` | Checks tables, constraints, permissions and migrations |
| `backend/tests/test_bookings_table.py` | Checks that the database refuses double-bookings |
| `backend/tests/test_isolation.py` | Checks that a session cannot reach another business's rows |
| `backend/tests/test_sync.py` | Checks that the database follows the config files |
| `backend/tests/test_availability.py` | Checks that only real, bookable slots are offered |
| `backend/tests/test_customers.py` | Checks customer matching and identity rules |
| `backend/tests/test_bookings.py` | Checks confirmation, retries and last-moment conflicts |
| `backend/tests/test_booking_changes.py` | Checks moves, cancellations, ownership and late changes |
| `backend/tests/test_daylight_saving.py` | Checks days when the clocks change |
| `backend/tests/test_concurrency.py` | Checks many callers acting at the same moment |
| `backend/tests/test_project_setup.py` | Setup and secret-safety tests |
| `frontend/app/` | The call page, its icon and its colors |
| `frontend/components/call-panel.tsx` | Choosing a business, starting a call and hanging up |
| `frontend/components/privacy-notice.tsx` | The notice shown before the microphone starts |
| `frontend/components/call-status.tsx` | Shows the connection and what the assistant is doing |
| `frontend/components/transcript.tsx` | Shows what was said |
| `frontend/lib/transcript.ts` | Puts LiveKit's pieces of text together into lines |
| `frontend/lib/api.ts` | Requests to the web API |
| `frontend/lib/call.ts` | One call in the browser, from opening the microphone to hanging up |
| `frontend/tests/` | Tests for the call page, with a stand-in for LiveKit |
| `frontend/package.json`, `frontend/pnpm-lock.yaml` | Web tools and exact package versions |
| `backend/pyproject.toml`, `backend/uv.lock` | Python version, tools and exact package versions |
| `.env.example` | Names of the settings, with no values |

## 2. Architecture

*Partly planned. The YAML files, PostgreSQL, the service layer, the LLM, the agent and the voice agent exist. Text chat and a microphone test run in a terminal. The FastAPI backend lists the businesses and starts voice calls. The web app has only the call page. The dashboard, and text chat on the web, are planned.*

```mermaid
flowchart TD
    Caller["Caller in browser"] --> Web["Next.js web app"]
    Admin["Admin"] --> Web
    Web -->|"token, text chat, dashboard"| API["FastAPI backend"]
    Web <-->|"live audio"| LK["LiveKit Cloud"]
    LK <--> Voice["Voice agent"]
    Voice <--> SP["AssemblyAI speech services"]
    Voice --> LLM["Gemini or Groq LLM"]
    API --> LLM
    Voice --> Services["Shared service layer"]
    API --> Services
    Services --> DB[("PostgreSQL")]
    YAML["Business YAML files"] -->|"validate and sync"| DB
```

| Part | Job |
|---|---|
| Web app | Call page and admin dashboard |
| FastAPI backend | Session tokens now. Text chat and dashboard data are planned |
| LiveKit Cloud | Carries live audio between browser and agent |
| Voice agent | Runs the conversation and calls tools |
| AssemblyAI | Turns speech into text and text into speech. LiveKit Inference is the backup |
| LLM | Understands the caller and chooses tools |
| Service layer | All booking rules, shared by every channel |
| PostgreSQL | Stores data and enforces the most important rules |
| YAML files | Describe each business |

## 3. One booking call, step by step

*These steps work in text chat. By voice, the automated tests use scripted speech, and one real microphone call has ended in a booking. A voice call starts in `take_call` in `backend/ringwell/voice.py` instead of `TextChat.open`.*

1. The caller picks a business. `TextChat.open` in `backend/ringwell/agent/text_chat.py` starts a call tied to that business.
2. The agent greets the caller and says it is an AI assistant and that the call is transcribed. `build_greeting` in `backend/ringwell/agent/prompt.py` writes this.
3. The caller asks for a service and a day. The agent works out the date from the current date in the business's timezone, which `build_instructions` includes with the next 14 dates.
4. `check_availability` in `backend/ringwell/services/availability.py` returns open slots, and the tool in `backend/ringwell/agent/tools.py` passes them to the LLM. *(Built.)* The agent is told to offer only those slots.
5. The agent collects name, phone number and the extra fields in the config.
6. The first `create_booking` call, in `backend/ringwell/agent/write_tools.py`, runs `prepare_booking` in `backend/ringwell/services/bookings.py`. It checks the details and saves a pending action. It does not book anything. *(Built.)*
7. The agent reads everything back and asks for a yes. Code writes these words in `backend/ringwell/agent/read_back.py`, and the LLM is not involved. *(Built.)*
8. After the caller replies, a second `create_booking` call passes the `confirmation_id` and runs `confirm_booking`, which checks everything again and books. *(Built.)*
9. PostgreSQL accepts the booking, or rejects it if the slot was just taken. *(Built.)* If rejected, the agent will offer other slots.
10. The transcript and tool calls are saved during the call, and the outcome when it ends. `CallSession` in `backend/ringwell/agent/call_session.py` does this. *(Built, except the delays.)*

## 4. Tech choices

**Installed now**

| Choice | Why | Alternatives | Trade-off |
|---|---|---|---|
| Python 3.13 | Supported by all the planned voice packages | Python 3.14 | Misses the newest language features |
| uv | Installs Python and exact package versions with one command | pip, Poetry | Contributors must install uv |
| pytest | Short, readable tests | unittest | One extra package |
| PostgreSQL 18 | Exclusion constraints and row-level security enforce key rules | SQLite, MySQL | Needs a running server |
| Docker Compose | Starts the same PostgreSQL version with one command | Installing PostgreSQL directly | Docker uses extra memory |
| psycopg 3 | Current PostgreSQL driver, with normal and async modes | asyncpg | Uses prebuilt binary files for easy setup |
| pydantic-settings | Checks settings at startup and hides passwords when printed | Reading environment variables by hand | One extra package |
| YAML and Pydantic | Readable files with strict checks | JSON, an admin form | Editing YAML suits technical users |
| tzdata | Gives every computer the same timezone list | The operating system's own list | Needs occasional updates |
| SQLAlchemy and Alembic | Mature database access and migrations | Raw SQL | Some PostgreSQL features still need hand-written SQL |
| phonenumbers | Reads phone numbers in many formats and countries | Our own pattern | One extra package |
| LiveKit Agents | Runs the conversation and its tools, and handles live audio, turns and interruptions | Pipecat, custom WebRTC | Ties the agent to one framework, and adds many packages |
| Gemini 3.5 Flash-Lite by default, Groq optional | Highest reported free daily quota of the options checked | Larger Flash models | A smaller model may follow instructions less reliably |
| AssemblyAI | One provider for both speech directions, an official LiveKit plugin, and $50 of free credit with no card | Deepgram, separate providers | One outage affects listening and speaking. Free accounts cannot opt out of model training |
| LiveKit Inference, with Cartesia models | A backup from a different company, using the LiveKit keys | A second direct account | The free plan stops at $2.50 a month |
| Ruff | Checks and formats code with one fast tool | Flake8 with Black | Does not check types |
| Next.js, TypeScript, Tailwind | One app for the call page and dashboard | Plain React with Vite | More framework than a small site needs |
| livekit-client | LiveKit's own browser library | LiveKit's ready-made React components | We write the buttons and messages ourselves |
| Vitest and Testing Library | Test the page as a visitor uses it, without a real browser | Jest, Playwright | Real microphones and browsers still need a check by hand |
| FastAPI, run by uvicorn | Works well with Pydantic and async Python | Django, Flask | Fewer built-in features, such as an admin site |

### Choosing the language model

`create_llm` in `backend/ringwell/llm.py` reads two settings from `.env`. Both can be blank.

| `LLM_PROVIDER` | Key needed | Model when `LLM_MODEL` is blank |
|---|---|---|
| `gemini` (default) | `GOOGLE_API_KEY` | `gemini-3.5-flash-lite` |
| `groq` | `GROQ_API_KEY` | `openai/gpt-oss-120b` |

Both models come back as the same LiveKit type, so no other code depends on the provider. A missing key stops the program with a message that names the key. Gemini always uses the normal Gemini API, never Google's paid Vertex AI service.

Tests use `FakeLLM` in `backend/tests/fake_llm.py`. It gives replies and tool calls from a script, and records what it was sent. It is not a provider setting, so the running app cannot select it.

## 5. Database

### Roles and databases

These exist now. `database/init/01_roles_and_databases.sql` creates them when PostgreSQL first starts.

| Role | Used for | Limits |
|---|---|---|
| `postgres` | First-time setup only | None. It is the built-in superuser |
| `ringwell_owner` | Migrations and test setup | Owns the databases, but is not a superuser |
| `ringwell_app` | The running app | Owns nothing, and cannot create or change tables |

There are two databases: `ringwell` for development and `ringwell_test` for tests, so tests never touch development data.

### Tables that exist now

`backend/ringwell/db/models.py` defines them, and the files in `backend/migrations/versions/` create them.

| Table | Holds | Belongs to | App role may |
|---|---|---|---|
| `businesses` | Slug, name, timezone, the whole validated config | None | Read |
| `services` | Name, duration, buffer, price | Business | Read |
| `resources` | Name, type, capacity | Business | Read |
| `resource_services` | Which resource offers which service | Resource and service | Read |
| `working_hours` | Weekly hours in local time | Business, and optionally a resource | Read |
| `customers` | Name and phone | Business | Read, add, update |
| `bookings` | Start, end, buffer end, status, extra fields, idempotency key | Customer, service and resource | Read, add, update |
| `pending_actions` | A prepared change, when it was prepared, when it expires, the booking it makes or changes | Call, and the booking once made | Read, add, update |
| `calls` | Text or voice, start, end, outcome | Business | Read, add, update |
| `transcript_turns` | Who spoke, what they said, when, and its place in the call | Call | Read, add |
| `tool_calls` | Tool name, arguments, result or refusal, how long it took, and its place in the call | Call | Read, add |
| `callback_requests` | Why a person is needed, a summary, name and phone, open or done | Call | Read, add, update |
| `call_passes` | When a voice call was allowed, answered and ended, and a code for the visitor | Business | Read, add, update, delete |

Constraints:
- Every table except `businesses` has a `business_id` that cannot be empty.
- Foreign keys between these tables include `business_id`, so a row cannot point to another business's data.
- A phone number is unique within one business, and must be in international format, such as `+15555550123`.
- Services need a positive duration and a price that matches its type. Resources need a positive capacity.
- One resource cannot have two overlapping bookings. Cancelled bookings are ignored.
- An idempotency key is unique within one business.
- A call has at most one callback request. It needs a name and phone number, except in an emergency.
- Opening time must be before closing time, and weekday 0 is Monday.

A resource with no rows in `working_hours` follows the business hours. Holidays, FAQs and policies stay in the `config` column.

Pending actions, callback requests, turns and tool calls all point to a saved call.

**Planned:** the delays of each turn will be added to `transcript_turns`. The speech provider and model names will be saved with every call, for the admin only.

### The rule that prevents double-booking

```sql
EXCLUDE USING gist (
  resource_id WITH =,
  tstzrange(starts_at, blocked_until, '[)') WITH &&
) WHERE (status <> 'cancelled')
```

In words: refuse a row if another active booking has the same resource and an overlapping time.

- **Buffer:** the blocked time runs to `blocked_until`, which includes cleaning or travel time.
- **Back to back:** `[)` leaves out the end moment, so one booking can start exactly when another finishes.
- **Cancelled bookings:** they stay as a record but do not block the time.
- **No gap to slip through:** a booking with no length would overlap nothing, so a separate check requires the start to be before the end.

### The rule that separates businesses

Every business table has row-level security, added by migration `0003`. PostgreSQL shows and accepts only rows that match the business chosen for the current transaction.

`Database.business_session(business_id)` in `session.py` is how the app reaches the data. It:
1. opens a transaction as the restricted app role
2. sets the business for that transaction only
3. commits at the end, or undoes everything if there is an error

- **Forgotten filter:** a query with no business filter still returns only the chosen business's rows.
- **No business chosen:** no rows are visible.
- **Shared connections:** the setting ends with the transaction, so the next user of the connection does not inherit it.

**What it does not cover.** The app chooses the business, so row-level security cannot help if the server picks the wrong one, or if someone can run their own SQL as the app role. The owner role is not limited by these rules, because migrations and config sync need every business.

## 6. Config system

Each business is one YAML file. `backend/ringwell/config/schema.py` defines the format, and `loader.py` reads the file and explains any problems.

**The demo businesses.** All three are fictional and use the same format.

| File in `businesses/` | Books | Extra details it must collect | Timezone |
|---|---|---|---|
| `juniper-salon.yaml` | A staff member | Whether it is a first visit | America/Chicago |
| `copper-fig.yaml` | A table that fits the party | Party size | America/New_York |
| `ninefold-repair.yaml` | A technician | Address and problem description | America/Phoenix |

They also differ on purpose in their opening hours, prices, buffers and policies. For example, the restaurant closes between lunch and dinner on Fridays and Saturdays and allows late changes, while the other two refuse them. Phoenix does not change its clocks, which will help test time handling.

| Section | Contains |
|---|---|
| `schema_version` | Always `1` for now |
| `business` | Slug, name, greeting, tone, timezone, currency, phone region |
| `hours` | Opening periods for each day. A missing day is closed |
| `holidays` | Closed dates |
| `services` | Name, duration, optional buffer, price |
| `resources` | Name, free-text type, capacity, hours, services offered |
| `booking_fields` | Extra details to collect: `text`, `integer`, `boolean` or `choice` |
| `policies` | Minimum notice, cancellation window, late changes, how far ahead to book, slot interval |
| `faqs`, `handoff_rules`, `forbidden_topics` | Text for the agent |

**How a config becomes instructions.** `build_instructions` in `backend/ringwell/agent/prompt.py` writes the LLM's instructions at the start of each call. It joins two parts:
- **Shared rules**, the same for every business: how to speak, never inventing facts, reading details back, emergencies and limits.
- **The business's own details:** tone, opening hours, upcoming holidays, policies, booking questions, FAQs, handoff rules and forbidden topics. Empty sections are left out.

The AI and transcription notice is in the code, so a config file cannot remove it. Services and prices are not in the instructions, because the agent will look them up with a tool. That keeps one source for them.

Instructions only guide the LLM. The service layer enforces identity, confirmation and booking rules even if the LLM ignores them.

**What is checked**
- Every value has the right type and a sensible range.
- Unknown and repeated fields are rejected, so a typo cannot be silently ignored.
- Each resource offers only services that exist, and every service has a resource.
- Resource hours stay within the business hours.
- Each service is short enough to fit in an opening period.
- No two services, resources, booking fields or holidays share a key or date.
- No two files share a slug.

**What errors look like.** Problems are listed together with their location:

```text
business.yaml: 2 problems
  - business.timezone: 'Chicago' is not a known timezone. Use a name such as America/Chicago
  - services[0].price: A 'fixed' price needs an amount
```

Counting starts at 0, so `services[0]` is the first service. Checks that compare sections, such as hours against services, run only once each section is valid by itself.

**To check a file**, run `uv run python -m ringwell.config path/to/business.yaml` from `backend/`.

**Matching group size to capacity.** A field with `matches_capacity: true` holds a number that must fit the resource, such as the number of guests at a table. Booking uses it to choose a large enough resource, and the instructions tell the agent to ask for it before looking for times.

**Adding a business.** No code changes are needed:
1. Write a file in `businesses/`, using an existing one as a guide.
2. Check it with the command above.
3. From `backend/`, run `uv run python -m ringwell.db.sync ../businesses`.

**How sync works.** `sync_configs` in `backend/ringwell/db/sync.py` makes the database match the files:
- Every file is checked first. If one is invalid, nothing changes for any business.
- Services and resources are matched by `key`, and businesses by `slug`. Changing a key or slug therefore creates a new item and deactivates the old one.
- Anything missing from the files is deactivated, not deleted. Adding it back reactivates the same row.
- Syncing the same files again changes nothing.

Existing bookings are left alone. If a staff member is removed, their upcoming bookings stay confirmed, and someone must move them by hand. Sync does not warn about this yet.

## 7. How the hard problems are handled

*Built, and used by text chat.*

| Problem | Approach |
|---|---|
| Double-booking | A PostgreSQL exclusion constraint rejects overlapping times for one resource, even when requests arrive together |
| Retries | The pending action's ID is the idempotency key, so a repeated call returns the same booking |
| Data isolation | The server session sets `business_id`. Row-level security blocks other businesses' rows if a query forgets the filter |
| Identity | The service layer requires a matching name and phone number before showing or changing a booking |
| Confirmation | The first call only prepares a change. The second runs it, and only after a new caller turn |

**How two-step booking works.** Both steps are in `backend/ringwell/services/bookings.py`.

`prepare_booking` checks the extra answers, the caller's identity and the slot. It saves the exact details in `pending_actions` and returns them for the read-back. It does not reserve the time or save a customer. Preparing again on the same call replaces the earlier version.

`confirm_booking` then runs these checks in one transaction:
1. The action belongs to this call. If it was already used, the same booking is returned.
2. It is less than 10 minutes old.
3. The caller has spoken since it was prepared. `CallState` counts this on the server.
4. Everything still matches what was read back, including the price and the resource. Another resource is never swapped in without asking.
5. The booking is saved with the pending action's ID as its idempotency key.

**How changes work.** `backend/ringwell/services/booking_changes.py` uses the same two steps for moving and cancelling, through the shared code in `pending.py`.
- **Ownership:** every query starts from the verified customer. Someone else's booking gives the same answer as one that does not exist.
- **Moving:** the same row is updated in one step. If the new time is lost, the booking keeps its original time. It also keeps its resource when that is free. If not, the read-back shows the change.
- **Cancelling:** the row is marked as cancelled and the time is free again.
- **Late changes:** each business sets a cancellation window. Inside it, `late_change: handoff` refuses and a callback is offered, while `allow` permits the change. The rule is checked again when the caller agrees. A booking that has started can never be changed.

**When two calls want the same slot.** Bookings for one resource take turns using a PostgreSQL advisory lock, so the second caller sees the first booking and is offered other times. If something skips the lock, the exclusion constraint still refuses the row.

Why both? A one-off check on 2026-12-31 ran 17 rounds of 8 simultaneous inserts with the constraint but no lock. Each round saved exactly one row, so the data stayed correct. However, 28 of the 136 attempts ended as deadlocks, which callers would experience as errors. The lock avoids that.

**How identity checks work.** `backend/ringwell/services/customers.py` has two ways in:
- `verify_customer` finds an existing customer, for example to change a booking. The name and phone number must both match.
- `get_or_create_customer` is for a new booking. An unknown number is saved as a new customer. A number saved under a different name is refused. After three failures, a callback is offered.

Names match if only capitals, accents, spaces or punctuation differ. Different spellings, such as "Jon" and "John", do not match. After three failures on one call, no more attempts are allowed, even with the right details. A `CallerIdentity` object on the server remembers the result for that call.

**How the LLM uses tools.** `build_read_tools` in `backend/ringwell/agent/tools.py` makes three tools for each call:

| Tool | What it returns |
|---|---|
| `get_services` | Names, lengths, prices in words, and who or what provides each service |
| `check_availability` | Free start times for up to 14 days, or the reason a day has none |
| `find_booking` | The caller's upcoming bookings, after checking their name and phone number |

- **The server decides the important things.** The business, the call and the current time come from `CallSession`. No tool has an argument for them.
- **Tools follow the config.** The LLM sees the business's own services and resources as the allowed values. Only businesses that book by group size get a `group_size` argument.
- **Errors say what to do next.** For example, after three failed identity checks the LLM is told to stop trying and offer a person.
- **Free times are sent as ranges**, such as "09:00 to 11:30, every 15 minutes", to save tokens.
- **One tool runs at a time in each call.** An LLM can request several at once. Without this, many guesses at a name sent together could all be checked before the first failure was counted.

**How the LLM changes bookings.** `build_write_tools` in `backend/ringwell/agent/write_tools.py` makes `create_booking`, `reschedule_booking` and `cancel_booking`. Each one is called twice:
1. With the details. Nothing changes. The tool returns the read-back and a `confirmation_id`, and the agent says the read-back word for word.
2. With only the `confirmation_id`, after the caller says yes. The tool makes the change.

**Code writes the read-back, not the LLM.** For example: "Here is the booking: Haircut on Tuesday, March 2, 2027 at 10:00 AM. Staff: Maya. Name: Ada Example. Phone: (212) 555-0123. Price: $55. First visit: yes. Is that all correct?" The labels come from the config. `Receptionist.llm_node` says it in place of the LLM's next reply, which also saves one request. A cancellation leaves out the phone number and price.

Four checks are in code, not left to the LLM:
- The caller must have spoken between the two calls. `CallSession.follow` counts the caller's turns from the conversation.
- If the second call carries different details, such as a new time after "yes, but make it eleven", it is refused. The new details must be read back first.
- If the caller speaks before the read-back is said, or interrupts it before the last detail, a "yes" changes nothing. The same details are read out again. Code compares the words that were spoken with the read-back. Answering during the final question is fine, because every detail has been heard by then.
- A `confirmation_id` works only on the same call, for the same kind of change, and for 10 minutes.

When a time is taken, the error includes that day's other times, which saves a request. Extra details, such as party size, are described to the LLM from the config.

**How text chat works.** `TextChat` joins the parts: it starts the call, runs the `Receptionist` agent and saves the outcome. It needs no audio and no LiveKit server. To try it, run this from `backend/`:

```bash
uv run python -m ringwell.chat juniper-salon
```

- **There is always a reply.** If the model fails, or uses too many tools without answering, the caller gets an apology and is asked to repeat. After three failures in a row, the chat says goodbye and ends.
- **Repeating "yes" is safe.** If a booking was saved but the reply failed, saying yes again returns the same booking.
- **Choosing a business:** row-level security hides every business until one is chosen. The database function `list_businesses` returns only the ID, short name and display name of active ones.

The planned evaluation will use the same class.

**How voice works.** LiveKit gives the voice agent one job for each call. `take_call` in `backend/ringwell/voice.py` finds the business, starts the call, creates the speech services and runs the same `Receptionist` as text chat.
- **The business comes from our server.** It is in the job's metadata, which only a holder of the LiveKit API secret can write. The caller cannot choose it.
- **Taking turns:** the speech-to-text service decides when the caller has finished. A small local voice detector notices when they interrupt.
- **How long it waits:** 0.128 seconds of silence if the sentence sounds finished, and 1.28 seconds if it does not. These are AssemblyAI's own defaults. The table below shows why they were chosen.
- **When the caller interrupts:** the agent stops, and only the words that were spoken are saved. After a noise with no words, LiveKit continues the sentence after two seconds.
- **No silence after a failure:** if the LLM fails, the agent apologizes. After three failures in a row, it says goodbye and ends the call.
- **No watching or recording:** LiveKit lets others in a room control the agent's session by default, and its dashboard can turn on recording. Both are off in code.
- **A clean ending:** when a call ends, fails or the caller leaves, the conversation, both speech connections and the database are closed, and the outcome is saved. If one step fails, the others still run.

To try it with this computer's microphone, see "Talk by voice" in `README.md`. This needs no LiveKit account.

**How the call page works.** The visitor picks a business, reads the notice and presses "I understand, start the call". `startCall` in `frontend/lib/call.ts` then does the rest.
1. It opens the microphone. Nothing is sent yet. If the visitor refuses, no call is used up.
2. It asks the API for a call, joins the room and sends the microphone's sound.
3. The page says "Connected" only once the agent can be heard. If nobody answers within 20 seconds, the call ends with a message.
4. However the call ends, the microphone is turned off. This includes hanging up, closing the page and the agent leaving.

**What the page shows during a call.** LiveKit sends the transcript and the agent's state to the room, so the backend needed no change.
- **Call states:** connecting, listening, thinking, speaking and reconnecting. After the call, the page says that it ended, or why it could not connect.
- **The assistant's lines** appear as the words are spoken. If the caller interrupts, the line stops there.
- **The caller's lines** are replaced each time the speech service corrects itself. A late, older version is ignored.
- **The transcript stays** on the page after the call, until the next call starts or the page closes. It is separate from the copy saved in the database.
- **Screen readers** announce only the connection. Reading out every line would talk over the call.

The notice says that the visitor talks to an AI, that their voice and words go to outside services that may use them for training, that the call is saved, and that they should not share real details.

The page gets the list of businesses from `GET /businesses`, which returns only their names and short names. Browsers let only the address in `WEB_ORIGIN` use the API.

**How the silence setting was chosen.** In a real call, the old limit of one second cut the caller off: "I want to fix my", then "Bathroom." Nine phrases were then spoken by a computer voice and sent to AssemblyAI with different limits, on 2027-01-02. Six of them had a pause of 0.7 to 1.6 seconds inside.

| Longest silence | Phrases split in two, out of 6 | Wait after a name or phone number | Runs |
|---|---|---|---|
| 1.0 s (old) | 4, 4 | About 1.3 s, when not split | 2 |
| 1.28 s (now) | 2, 3, 2, 2 | About 1.6 s | 4 |
| 1.6 s | 2, 2 | About 1.9 s | 2 |
| 2.0 s | 1, 1 | About 2.3 s | 2 |

- Sentences that sound finished ended after about half a second with every limit.
- "No." followed by "After three PM" was always split, because "No." sounds finished.
- This is a small test with one computer voice. Real callers pause differently.

**How a browser gets a call.** `POST /calls` in `backend/ringwell/api.py` takes the business's short name and nothing else. Any other field is refused.
1. The API checks the limits below and saves a pass in `call_passes`.
2. It returns two things: the LiveKit URL and a signed token. The token works for two minutes, for one room, and allows only a microphone.
3. When the caller joins, LiveKit creates the room and sends the agent there. The token names the business and the pass, and the browser cannot change them.
4. The agent uses up the pass and starts the call. If the pass was already used, it closes the room, which disconnects the caller.

A pass is needed because a LiveKit token can be used again until it expires, and its expiry does not end a call.

| Setting in `.env` | Default | Limits |
|---|---|---|
| `CALL_MAX_MINUTES` | 5 | Length of a call. The agent then says goodbye and hangs up |
| `CALL_MAX_AT_ONCE` | 3 | Calls at the same time |
| `CALL_MAX_PER_MINUTE` | 4 | New calls a minute. AssemblyAI's free limit is 5 |
| `CALL_MAX_PER_VISITOR_PER_HOUR` | 5 | Calls an hour from one network address |
| `CALL_MAX_PER_DAY` | 30 | Calls in any 24 hours |

- All limits except the one for visitors count every business together, because they share the same free accounts.
- At the default limits, listening costs at most about $1.13 a day: 30 calls of 5 minutes at $0.45 an hour. Speaking and the LLM are extra.
- Requests take turns, so several at the same moment cannot pass a limit together.
- A refused request gets status 429 and the number of seconds to wait.
- Network addresses are not saved. A code made with a secret key tells visitors apart.
- A business's passes older than a day are deleted when it gets its next call.
- Microphone tests in the terminal do not use passes, so the daily and visitor limits do not count them.

**How the speech provider is chosen.** `create_speech` in `backend/ringwell/speech.py` reads `SPEECH_PROVIDER` from `.env`. It is a deployment setting. Callers never see it, and no web page or request can change it.

| `SPEECH_PROVIDER` | Keys needed | Listening | Speaking |
|---|---|---|---|
| `assemblyai` (default) | `ASSEMBLYAI_API_KEY` | `assemblyai-stt-3-7-realtime-agent` | `assemblyai-tts-1-1` |
| `livekit` (backup) | `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | `cartesia/ink-2` | `cartesia/sonic-3.5` |

- **Switching is manual.** Change the setting and restart the voice agent. There is no automatic failover, and LiveKit's own fallback for speaking is turned off.
- **Mistakes stop the start.** An unknown provider or a missing key gives a clear error that never shows a key.

Prices and limits, checked on 2027-01-02:

| | AssemblyAI | LiveKit Inference with Cartesia |
|---|---|---|
| Listening | $0.45 an hour while the connection is open, even in silence | $0.009 a minute |
| Speaking | $15 per million characters | $50 per million characters |
| Free use | $50 of credit, no card needed | $2.50 a month, then new requests fail |
| Free limit | 5 new listening and 5 new speaking sessions a minute, counted separately | 5 open connections for each model |

A call normally opens one session of each kind, so a free AssemblyAI account can start about five calls a minute. A speaking session closes after two minutes without use, so a long silence can use another. The automated tests use scripted speech and open none.

**What is saved about a call.** `CallSession.start` saves the call, `follow` listens to the conversation, and `end` saves the outcome.
- Turns and tool calls share one count, so together they show the exact order of events.
- Refused tool calls are saved with the reason the LLM was given. For an unexpected error, only its type is saved.
- Rows are saved in the background, so the caller does not wait. If a row cannot be saved, the call carries on and the failure is logged without what was said.
- The outcome comes from the database, not from the LLM. If several things happened, an emergency counts first, then a callback, then the last booking change.
- If the server stops during a call, the call stays without an end, and its last few rows may be missing.

**How a caller reaches a person.** Calls cannot be transferred, so the agent offers a callback. `request_human` in `backend/ringwell/agent/human_tool.py` saves the reason, a short summary, a name and a phone number. Staff will see these in the dashboard. *(Dashboard planned.)*
- The reason comes from a fixed list, so the evaluation can count unnecessary handoffs.
- The name and phone number only say whom to call. They do not verify the caller.
- Asking again on the same call updates the same request.

**What happens in an emergency.** The LLM calls `request_human` with the reason `emergency`. From then on, code refuses every other tool on that call, even a booking that was already read back. Each refusal reminds the LLM to send the caller to local emergency services.
- No name or phone number is needed.
- The stop happens before anything is saved, so it works even if the database is down.
- It lasts for the whole call, even after a false alarm. The caller can call again.
- The LLM still has to recognise the emergency. How reliably it does is not measured yet.

**How the availability search works.** `check_availability` exists now. For each day it:
1. checks that the day is not in the past, too far ahead, a holiday or a closed day
2. keeps the resources that offer the service and are large enough, smallest first
3. lists every start time where the service finishes before closing
4. removes times inside the minimum notice period
5. removes times that overlap a booking, including buffers

If nothing is left, it returns the reason, such as `holiday`, `not_working` or `full`. The agent can then explain why without guessing. A slot is only a snapshot, because someone else may take it. The database constraint makes the final decision.

One limit: code can check that the caller replied, but the LLM judges whether the reply was a clear yes.

## 8. Decision log

| Date | Decision | Options considered | Reason |
|---|---|---|---|
| 2026-12-31 | Keep all business details in config | Config, or code per business | A new business should need no code change |
| 2026-12-31 | Prevent double-booking in the database | Database constraint, or application check only | An application check can fail when requests arrive together |
| 2026-12-31 | Make resource type free text | Free text, or a fixed list | A fixed list would need a code change for a new kind of business |
| 2026-12-31 | Prepare, then confirm, every change | Two-step action, or prompt instruction only | Code can enforce the step order, while a prompt cannot |
| 2026-12-31 | Add row-level security | Query filters only, or filters plus database rules | A missed filter should not expose another business's data |
| 2026-12-31 | Use Deepgram Flux to detect the end of a turn. *Replaced on 2027-01-02* | Flux, or LiveKit's turn detector | LiveKit's fallback model runs locally and uses about 310-340 MB of memory |
| 2026-12-31 | Allow LiveKit's small voice-activity detector locally | Allow it, or find a cloud-only method | Interruption handling needs it, and it is not a speech-to-text or language model |
| 2026-12-31 | Stay on free tiers and spread evaluation over days | Free and slower, or paid and faster | The project must not need payment |
| 2026-12-31 | Refuse late changes and offer a human by default | Refuse, or allow | Safer default. Each business can change it in config |
| 2026-12-31 | Create folders only when they have content | Add as needed, or create empty folders now | The repo should show only what exists |
| 2026-12-31 | Run the app as a role that owns nothing | Separate app role, or one role for everything | Table owners normally bypass row-level security and can switch it off |
| 2026-12-31 | Use a separate test database | Separate database, or share the development one | Tests should never change development data |
| 2026-12-31 | Fail, not skip, when PostgreSQL is down | Fail, or skip the tests | A skipped safety test can look like a pass |
| 2026-12-31 | Read times and dates as text | Text, or standard YAML 1.1 rules | YAML 1.1 reads an unquoted `10:30` as the number 630 |
| 2026-12-31 | Reject repeated keys in a file | Reject, or keep the last one | Keeping the last one hides mistakes |
| 2026-12-31 | Keep hours within one day | Same day only, or past midnight | Simpler slot rules. Closing at or after midnight is not supported |
| 2026-12-31 | Test that the code mentions no business name or type | Automatic test, or code review only | The main promise of the project should not depend on someone noticing |
| 2026-12-31 | Include `business_id` in foreign keys | Include it, or use the row ID only | The database itself rejects links between two businesses |
| 2026-12-31 | Let the app read business settings but not change them | Read only, or full access | A bug or misled LLM cannot change prices or hours. Config sync will use the owner role |
| 2026-12-31 | Use UUIDv7 IDs | UUIDv7, or counting numbers | IDs do not reveal how many bookings exist, and still sort by time |
| 2026-12-31 | Keep holidays, FAQs and policies in the config column | JSONB, or a table for each | They are read as a whole and nothing links to them |
| 2026-12-31 | Store when the resource is free again | Store `blocked_until`, or add the buffer when checking | Changing a service's buffer later does not alter existing bookings |
| 2026-12-31 | Keep cancelled bookings | Keep, or delete | They are a record of what happened. The app role cannot delete bookings |
| 2026-12-31 | Choose the business for one transaction at a time | Per transaction, or per connection | Connections are shared, so a longer setting could leak to another caller |
| 2026-12-31 | Use async database access in the app | Async, or normal | Voice calls and web requests can wait for the database without blocking each other |
| 2026-12-31 | Deactivate items removed from a file | Deactivate, or delete | Old bookings still need the service and resource they used |
| 2026-12-31 | Sync all businesses together or not at all | All together, or one at a time | A half-finished sync is harder to understand and repair |
| 2026-12-31 | Return a reason when a day has no slots | A reason, or an empty list | The agent must not invent an explanation |
| 2026-12-31 | Offer the smallest suitable resource first | Smallest first, or any order | Two guests should not take a table for eight |
| 2026-12-31 | Let a buffer run past closing time | Allow, or require it to fit | No customer is present during cleaning or travel |
| 2026-12-31 | Pass the current time into services | Pass it in, or read the clock inside | Tests and evaluation can use a fixed date |
| 2026-12-31 | Refuse a saved phone number given with a different name | Refuse and offer a human, accept, or replace the name | Accepting could let someone act as another customer. The cost is that two people sharing a phone cannot both book without help |
| 2026-12-31 | Do not accept similar-sounding names | Exact letters, or a close match | Safer. How often speech-to-text causes false refusals must be measured in the evaluation |
| 2026-12-31 | Accept phone numbers that are possible but not in use | Possible, or confirmed as real | The demo uses fictional numbers |
| 2026-12-31 | Do not reserve the slot during the read-back | Check again when confirming, or hold the slot | Simple, and abandoned calls leave nothing blocked. The slot can be lost while the caller decides |
| 2026-12-31 | Require a new yes if anything changed | Ask again, or book with the new details | The caller agreed to what they heard, including the price |
| 2026-12-31 | Take turns on each resource when booking | Lock first, or rely only on the constraint | Two inserts at the same moment can deadlock. The constraint stays as the final guard |
| 2026-12-31 | Move a booking by updating its row | Update, or cancel and book again | The caller can never lose the old time without getting the new one |
| 2026-12-31 | Apply the cancellation window to moves as well | Both, or cancellations only | Moving late leaves the same empty slot as cancelling late |
| 2026-12-31 | Keep the same resource when moving, if it is free | Keep it, or take the first free one | People usually want the same staff member |
| 2027-01-01 | Use LiveKit's model interface for text chat as well as voice | LiveKit's interface, or our own wrapper | Text and voice can share one agent and one set of tools |
| 2027-01-01 | Name the default models in our code | Name them, or use the plugin's default | A package update cannot quietly change the model and the evaluation results |
| 2027-01-01 | Keep the fake model in the tests folder | Tests only, or a provider setting | A wrong setting can never put a scripted model in front of callers |
| 2027-01-01 | Put hours, policies and FAQs in the instructions, but look up services and prices with a tool | All in the instructions, or a split | No tool returns hours or FAQs. Keeping prices in one place avoids two answers |
| 2027-01-01 | Write the tool definitions from the config | From the config, or the same for every business | The LLM sees only valid services, and no questions that do not apply |
| 2027-01-01 | Confirm with an ID from the first call | An ID, or repeating all the details with "the caller agreed" | The ID ties the yes to exactly what was read back |
| 2027-01-01 | Refuse a confirmation that carries different details | Refuse, or ignore the differences | Ignoring them could book the old time after the caller changed it |
| 2027-01-01 | Run one tool at a time in each call | One at a time, or together | Guesses sent together could get past the limit of three identity attempts. Lookups are quick, so little time is lost |
| 2027-01-02 | Stop every tool after an emergency | Every tool, or only the ones that book | Nothing should draw the caller back into booking. Any new tool is stopped too unless it says otherwise |
| 2027-01-02 | Keep the stop for the whole call | Whole call, or let the caller continue | Code cannot tell a false alarm from a caller who is confused or in danger |
| 2027-01-02 | Offer a callback, not a transfer | Callback, or say "connecting you" | The system cannot transfer calls, so the agent must not promise it |
| 2027-01-02 | Save the transcript in the background | Background, or wait for each save | The caller never waits for the record. The last few rows can be lost if the server stops |
| 2027-01-02 | Work out the outcome from the database | Database, or ask the LLM | The LLM could say it booked something when it did not |
| 2027-01-02 | Let the app add to the transcript but not change it | Add only, or full access | A record of what happened should not be edited |
| 2027-01-02 | Start text chat in the terminal | Terminal, or a web API now | A web API needs call limits first, which come with the session token endpoint |
| 2027-01-02 | Allow 8 tool steps in one turn | 8, or LiveKit's default of 3 | After 3, LiveKit stops and says nothing |
| 2027-01-02 | List businesses through one database function | A function, or a looser security rule | It shows three public columns and nothing else |
| 2027-01-02 | Write the read-back in code | Code, or ask the LLM to include everything | The caller always hears every detail. The wording is less natural, and longer than the agent's other replies |
| 2027-01-02 | Use AssemblyAI instead of Deepgram for listening, speaking and detecting the end of a turn | AssemblyAI, or wait for Deepgram | Deepgram sign-up was failing, so there was no key to build with. AssemblyAI covers both directions and has an official LiveKit plugin |
| 2027-01-02 | Use Cartesia models for the LiveKit backup | Cartesia, or AssemblyAI's models through LiveKit | The same models would not help if AssemblyAI were down. The voice and accuracy will differ between providers |
| 2027-01-02 | Switch speech provider by hand | By hand, or automatic failover | Failover could use up the small backup credit unnoticed, and mix providers in the evaluation results. Someone must act during an outage |
| 2027-01-02 | Read the details again if the caller cut them off | Read again, stop the caller from interrupting, or accept the yes | The caller can always interrupt, and never agrees to something they did not hear. Someone in a hurry hears it twice |
| 2027-01-02 | Wait up to 1.28 seconds for a caller who pauses | 1.0, 1.28, 1.6 or 2.0 | Fewer callers are cut off than with 1.0. Waiting 2.0 cut off fewer still, but made every name and phone number feel slow |
| 2027-01-02 | Turn off early replies in voice calls | Off, or LiveKit's default of guessing before the caller finishes | Guesses use extra LLM requests, which are limited, and could use up a read-back. Replies may start slightly later |
| 2027-01-02 | Give each call a pass that works once | A pass, or LiveKit's token alone | A token can be used again until it expires, which would get around the limits |
| 2027-01-02 | Count calls in PostgreSQL | PostgreSQL, memory, or Redis | The API and the voice agent share the counts, and a restart does not reset them. Each request needs a short lock |
| 2027-01-02 | Let LiveKit send the agent when the caller joins | On joining, or when the token is made | Someone who never joins uses no agent time |
| 2027-01-02 | Tell visitors apart by network address, saved only as a code | Address, or a sign-in | Callers need no account. People who share a network also share the limit |
| 2027-01-02 | Open the microphone before asking for a call | Before, or after | A visitor who blocks the microphone does not use up one of the limited calls |
| 2027-01-02 | Let the page call the API directly, from one allowed address | Directly, or through the Next.js server | Through the server, every visitor would share one network address and one limit. The API needs a list of allowed pages |
| 2027-01-02 | Show the transcript from LiveKit's text streams | Streams, or read it back from our API | It appears as people speak, and nobody needs access to saved calls. It can differ slightly from the saved copy |
| 2027-01-02 | Say "Connected" only when the agent can be heard | Then, or on joining the room | A visitor is never told to speak to an empty room |
| 2027-01-01 | Write out the next 14 dates with their weekdays | List them, or let the LLM work them out | LLMs can match weekdays to dates wrongly. It makes the instructions slightly longer |

## 9. Problems log

| Date | Symptom | Cause | Fix | Lesson |
|---|---|---|---|---|
| 2026-12-31 | `pnpm --version` fails and asks for Node 22.13 or newer | The development machine has Node 21.7.3 | Upgraded to Node 24 on 2027-01-02 | Check tool versions before starting a phase |
| 2026-12-31 | Many table tests failed because the tables were missing | The test that undoes migrations saved its changes, because Alembic had started its own transaction | Start a transaction first and roll it back after the test | Tests that change shared state must prove they put it back. Two tests had also passed on an empty database, so they now check that the tables exist |
| 2026-12-31 | The test run hung and never finished | Cleanup used `TRUNCATE`, which waited for a lock held by another open test connection | Use `DELETE`, which does not need that lock | A lock wait looks like a hang. Test connections now give up after five seconds |
| 2026-12-31 | Asking for 02:00 on the day the clocks go forward prepared a booking for 03:00 | That hour does not exist, and Python quietly uses the next one | Check that the local time survives a trip to UTC and back. If not, refuse it and offer other times | Never let a library choose a different time for the caller |
| 2026-12-31 | The minimum notice could be an hour too short on that day | Hours were added to a local time, which ignores the clock change | Convert the current time to UTC when a request starts | Do time arithmetic in UTC, and use local time only for display and input |
| 2027-01-01 | A missing `DB_APP_PASSWORD` produced an error that showed the other database passwords | Pydantic includes the values it received in its error messages | Hide input values in settings errors | Marking a value as secret does not protect it before validation finishes. Test error messages too |
| 2027-01-01 | The test for guesses sent together passed even with the protection removed | The requests happened not to overlap, so nothing was being tested | Slow the lookup down in the test so that they must overlap | Remove the protection once and check that its test fails |
| 2027-01-02 | The agent offered to "connect you with a member of staff" | The instructions said to "pass the caller to a person", but calls cannot be transferred | Say that a person can call back, and add a rule that calls cannot be transferred | Check the wording of instructions against what the system can really do |
| 2027-01-02 | In tests, a caller could be asked to repeat themselves just as the chat was closing | LiveKit closes a conversation shortly after its fourth failure in a row | Count failures in `TextChat`, and say goodbye after three | Decide when to stop in our own code, before a library does it silently |
| 2027-01-02 | A caller could interrupt a read-back and then agree to details they had not heard | The code noted when a read-back started, but not whether it was finished | Compare the words that were spoken with the full read-back | Starting to say something is not the same as the caller hearing it |
| 2027-01-02 | In a real call, the agent answered in the middle of the caller's sentence | One second of silence ended the turn | Wait up to 1.28 seconds, after comparing four limits | Try settings with pauses like those of real callers |
| 2027-01-02 | In manual checks, Gemini left the price, and sometimes other details, out of the read-back | The LLM wrote it in its own words | Write it in code and say it without asking the LLM | If something must always be said, do not leave it to an instruction |
| 2027-01-02 | The read-back of a saved booking listed the extra details in a different order from the config | PostgreSQL's `jsonb` type does not keep the order of keys | Take the order from the config | A new test that compared the whole sentence found this. Checking for single words would have missed it |
| 2027-01-02 | Someone in the same LiveKit room could have read the conversation and sent the agent messages | LiveKit's `session_host` option is on by default, which a log message in a test showed | Turn it off, with a test | Read the logs of passing tests, and check a library's defaults before making anything public |
| 2027-01-02 | LiveKit refused every token and the voice agent | The secret in `.env` was a row of dots, copied from the hidden version on LiveKit's page | Add the real secret, and stop at startup with a clear message if dots are used | A setting that is present can still be wrong. Automated tests use made-up keys and could not find this |
| 2027-01-02 | In a live check, a refused caller stayed connected to an empty room | For its first few seconds, LiveKit says a new room is not found, and its `delete_room` helper ignores that answer | Keep trying until the room is closed. In a second live check the caller was disconnected after about two seconds | Try the real service before calling something done. The scripted test had passed |
| 2027-01-02 | One test failed once while cleaning up, and passed when run again | Tests ended without waiting for background saves, so a slow one could be cut off while holding a lock | Wait for the saves at the end of each test | Do not just run a failing test again. Slowing the saves down made the failure easy to repeat |
| 2027-01-02 | The call page said "Ringwell cannot be reached right now" | Another project was using port 8000, so Ringwell's API could not start and the page reached the other program | Move Ringwell's API to port 8010 | Avoid the most common ports, and check which program is really answering |
| 2027-01-02 | In a real browser check, the first call stayed on "Connecting" and never reached the API | Unknown. It stopped at or before opening the browser's fake microphone | Open. The next attempt worked, and so did 12 repeats with a stand-in API. The visitor can press Cancel | Write down what cannot be explained yet |

## 10. Testing and evaluation

**Tests:** start PostgreSQL, then run `uv run pytest` from `backend/`. The tests check that:
- the package is installed
- `.env.example` contains names but no values
- git ignores `.env` files but not `.env.example`
- required database settings cannot be blank, and passwords are hidden when settings or their errors are printed
- the provider and model follow the settings, and a missing key is reported by name
- Gemini cannot be switched to paid Vertex AI by an environment variable
- the scripted model can run a LiveKit conversation that calls a tool
- the greeting for every business says it is an AI and that the call is transcribed
- the instructions contain everything in the business's config, and nothing from another business
- dates in the instructions are local to the business, including when the clocks change
- no tool lets the LLM choose the business, the call or the time
- wrong tool arguments are refused with an explanation
- eight wrong names and one right one sent together still stop after three attempts
- the tools change nothing until the caller replies, and a repeated confirmation books once
- a confirmation with different details is refused
- a read-back contains every detail, is said word for word without asking the model, and is never said after an emergency
- a caller cannot confirm details they never heard, also when they interrupt the read-back
- a caller cannot change someone else's booking through the tools
- a callback needs someone to call, except in an emergency
- an emergency stops every other tool on that call, and no other call
- the caller is told to get help even if the request cannot be saved
- a whole conversation is saved in order, and a booking in it needs the caller's reply
- a failed save does not stop the call, and does not put what was said in the server's log
- the outcome of a call matches what was saved
- for each demo business, a caller can book, be asked for a missing detail, cancel, and be stopped after an emergency
- the same person can book with all three businesses, and each one sees only its own booking
- the chat always replies, even when the model fails
- a caller can book by voice, and hears the same read-back as in text
- a failed model gets a spoken apology, and the call ends after three failures in a row
- the business comes from the job, and a job without one is refused
- AssemblyAI is the default speech provider, and the setting switches to the backup
- an unknown provider or missing key stops the start, and no key is printed
- both speech connections close when a call ends or cannot start
- a browser gets only the LiveKit URL and a token, and the token allows one room, one microphone and two minutes
- a request cannot name a speech provider or anything else except the business
- only our own pages can use the API from a browser, and they see only the names of businesses
- the notice comes first, and the microphone stays off until the visitor agrees
- the microphone turns off however a call ends
- a blocked microphone, a refused call and an agent that never answers each get a clear message
- the transcript grows as people speak, corrections replace the right line, and its text can never run as code
- the page shows what the assistant is doing, and says when the connection drops
- each call limit works, also for requests at the same moment
- a pass works once, and the line is free again after the call
- a refused caller's room is closed, even if LiveKit does not find it at first
- a call ends with a goodbye when its time is up
- the app role has no special powers, and cannot create tables or change ones it can use
- invalid configs are rejected, and the message names the field and the reason
- sync saves every business, updates the same rows, and changes nothing when run again
- removed items are deactivated, can return, and do not affect existing bookings
- one invalid file stops the whole sync
- only free times within working hours, notice and capacity limits are offered
- every empty day has the right reason
- the database accepts every slot that the search offers
- preparing books nothing, and confirming needs the caller to speak first
- repeating a confirmation, even ten times at once, makes one booking
- a lost slot, a changed price or an expired read-back stops the booking
- callers can find, move and cancel only their own bookings
- a failed move keeps the original time
- late changes follow each business's rule
- slots are correct on days when the clocks change
- 50 callers confirming one slot together make exactly one booking, and the other 49 are told it is taken
- 50 callers booking, moving and cancelling at random never cause a double-booking
- the constraint alone still allows only one booking if the lock is skipped
- a caller must match both name and phone number, and has three attempts
- a failed lookup gives the same message whether the name or the number was wrong
- ten first calls at once from one person save one customer
- the three demo configs are valid and book the right kind of resource
- the models match the migrations, and migrations can be undone and reapplied
- impossible services, hours and phone numbers are rejected by the database
- a resource cannot be linked to another business's service
- the app role can change bookings and customers but not business settings
- the database refuses overlapping bookings, including the buffer, but allows back-to-back ones
- cancelling frees the time, and a cancelled booking cannot return to a time that is taken
- a repeated idempotency key is refused
- every business table has row-level security
- a session cannot read, add, change or give away another business's rows, even with no filter in the query
- the chosen business does not leak between transactions or between sessions running together
- the code contains no business name, and never uses a service, resource or resource type from a config as a fixed value

These use a scripted model and scripted speech, never real ones, so they do not show whether a real model follows the instructions. The evaluation will measure that. No receptionist behavior is tested yet.

The call page has its own tests. Run `pnpm test` from `frontend/`.

**Evaluation method (planned):** at least 60 scenarios, 20 per business. A simulated caller runs each one in text mode, and a smaller set uses real audio. Pass or fail comes from the final database state wherever possible.

| Measure | Result | Runs |
|---|---|---|
| Task success | Not measured yet | 0 |
| Wrong bookings | Not measured yet | 0 |
| Unnecessary handoffs | Not measured yet | 0 |
| Median delay | Not measured yet | 0 |
| p95 delay | Not measured yet | 0 |
| Fourth business, config only | Not measured yet | 0 |

## 11. Security, privacy and limits

**In place now:**
- `.gitignore` excludes `.env` files and private notes. A test fails if `.env.example` contains a value. It does not scan other files for secrets.
- The database has a restricted role, ready for the app, that owns nothing and cannot change business settings.
- Row-level security limits each app session to one business.
- Database errors in the server's log do not include names, phone numbers or what was said.
- Local PostgreSQL accepts connections only from the same computer.
- Speech and LiveKit keys are read only by the backend, hidden when settings are printed, and never included in startup errors.
- A browser gets only the LiveKit URL and a short-lived token for one room, never an API key. Call limits protect the free accounts.
- A notice before the microphone starts asks visitors not to share real details.

**Planned:**
- An admin login and automatic deletion of demo data.

**Privacy:** use fake customer data only. Transcripts and tool calls contain names, phone numbers and addresses, and are kept until automatic deletion is built. AssemblyAI's free accounts cannot opt out of model training, and Google states that it uses free-tier Gemini data to improve its products, so the call page warns visitors not to share real details.

**Known limits of the design**
- A name and phone number are weak proof of identity. The limit of three attempts applies to one call, so a new call starts again.
- Trying to book reveals whether a phone number is already saved under another name.
- Two people who share a phone number cannot both book without a human.
- Speech-to-text can mishear names and numbers.
- The instructions use about 1,100 tokens and are sent with every request. Groq's free limit is 8,000 tokens a minute. A quick manual check on 2027-01-01 reached it in the third short conversation.
- In two manual checks, the Groq model asked for the party size again after the caller had already said it. Gemini did not in its one check. How often this happens is not measured yet.
- The read-back is complete but long. In one call it took about 20 seconds, and a caller who interrupts it hears it again from the start.
- A caller who pauses for longer than 1.28 seconds in the middle of a sentence can still be cut off.
- If listening or speaking keeps failing, LiveKit ends the call without an explanation.
- Someone who uses a token again within seconds of hanging up can stay in an empty room. No agent joins, so no speech or LLM is used, but it can use up LiveKit's free connection minutes.
- In two test calls with a computer voice, the assistant often needed 5 to 7 seconds to start answering. This is not a proper measurement. Delays will be recorded for every turn later.
- The API runs only on the same computer for now. Behind a hosting service, every visitor could look like one address until that is set up.
- Someone with many network addresses can use up the day's calls for everyone.
- The LLM still judges whether the caller's reply means yes.
- Free LLM quotas limit how quickly the evaluation can run.
- Free hosting sleeps when idle, so the first call may be slow.
- Joined tables, group bookings across resources and closing at or after midnight are not supported.

**At larger scale, these would change:** paid quotas, always-on hosting, stronger identity checks, separate logins for each business, and monitoring with alerts.

## 12. Glossary

| Term | Meaning |
|---|---|
| Agent | The program that holds the conversation and calls tools |
| Buffer | Time kept free after a booking |
| Exclusion constraint | A database rule that rejects rows that conflict, such as overlapping times |
| Idempotent | Safe to repeat: doing it twice has the same result as once |
| JSONB | A PostgreSQL column type for structured data with flexible fields |
| LLM | Large language model, which understands and writes text |
| p95 delay | 95% of delays are at or below this value |
| Migration | A saved, ordered change to the database tables |
| Pending action | A prepared change waiting for the caller's yes |
| Role | A database login with its own permissions |
| Resource | Anything that can be booked, such as a person or a table |
| Row-level security | A database rule that limits which rows a session can see |
| Tool | A function the LLM can ask the program to run |
| Turn | One person's part of the conversation before the other speaks |
| Voice-activity detector | A small program that detects whether someone is speaking |
