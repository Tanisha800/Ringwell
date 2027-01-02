"""Talk to a business from the terminal: python -m ringwell.chat SLUG"""

import argparse
import asyncio
import logging
import sys
import threading

from sqlalchemy.exc import SQLAlchemyError

from ringwell.agent.text_chat import TextChat
from ringwell.db.session import Database
from ringwell.llm import create_llm
from ringwell.settings import DatabaseSettings, LLMSettings

STOP_WORDS = {"quit", "exit"}


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ringwell.chat",
        description="Talk to a business by text. Bookings are saved in the local database.",
    )
    parser.add_argument("business", nargs="?", help="such as the name of its config file")
    slug = parser.parse_args().business

    # LiveKit's own messages would appear in the middle of the chat.
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(_chat(slug))
    except ValueError as error:  # A missing API key or setting.
        print(error, file=sys.stderr)
    except SQLAlchemyError:
        print("Could not use the database. Is PostgreSQL running and up to date?", file=sys.stderr)
    except KeyboardInterrupt:
        print()
        return 0
    return 1


async def _chat(slug: str | None) -> int:
    database = Database(DatabaseSettings())
    try:
        businesses = {item.slug: item for item in await database.list_businesses()}
        if slug not in businesses:
            print("Choose a business:", *businesses, sep="\n  ", file=sys.stderr)
            return 1

        async with (
            create_llm(LLMSettings()) as model,
            TextChat.open(database, businesses[slug].id, model) as chat,
        ):
            print('Type "quit" to stop. Use made-up details only.\n')
            print(f"Agent: {chat.greeting}")
            while chat.is_open:
                text = await _read_line("You: ")
                if text is None or text.strip().casefold() in STOP_WORDS:
                    break
                if text.strip():
                    print(f"Agent: {await chat.send(text)}")
        print(f"\nOutcome: {chat.outcome}")
        return 0
    finally:
        await database.close()


async def _read_line(prompt: str) -> str | None:
    """Wait for a line without stopping the conversation. Returns None at the end of input."""
    loop = asyncio.get_running_loop()
    line: asyncio.Future[str | None] = loop.create_future()

    def read() -> None:
        try:
            text = input(prompt)
        except EOFError:
            text = None
        loop.call_soon_threadsafe(lambda: line.done() or line.set_result(text))

    # A daemon thread, so that Ctrl-C can end the program while it is still waiting.
    threading.Thread(target=read, daemon=True).start()
    return await line


if __name__ == "__main__":
    sys.exit(main())
