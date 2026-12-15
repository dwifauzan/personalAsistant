"""Telegram bot: chat with the local Ollama agent and get calendar reminders."""

import asyncio
import logging
import os
import signal
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from agent import TZ, Agent, tool_models

load_dotenv()
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = int(os.environ["TELEGRAM_CHAT_ID"])
REMIND_MINUTES = int(os.getenv("REMIND_MINUTES_BEFORE", "10"))
HISTORY_TURNS = 20
TG_LIMIT = 4000

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs the bot token in every URL
log = logging.getLogger("bot")

agent: Agent
history: list[dict] = []
# shortcut: kept in memory, so a restart inside the reminder window can repeat one; persist it if that bothers you.
announced: set[str] = set()


async def reply(update: Update, text: str) -> None:
    text = text.strip() or "(empty reply)"
    for i in range(0, len(text), TG_LIMIT):
        await update.effective_message.reply_text(text[i : i + TG_LIMIT])


def fmt_event(e: dict) -> str:
    start = e["start"]
    when = "all day" if "T" not in start else datetime.fromisoformat(start).strftime("%a %d %b %H:%M")
    return f"• {when}  {e['title']}"


async def on_start(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await reply(update, f"E.V is ready. Model: {agent.model}\n/today, /model [name], /reset")


async def on_today(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(ZoneInfo(TZ))
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ok, data = await agent.call("list_events", {"start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat()})
    if not ok:
        await reply(update, data)
    else:
        await reply(update, "\n".join(map(fmt_event, data)) or "Nothing today.")


async def on_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    models = await tool_models()
    if context.args:
        if context.args[0] not in models:
            await reply(update, f"Not a local model with tool support. Pick one of:\n" + "\n".join(models))
            return
        agent.model = context.args[0]
    lines = [("✓ " if m == agent.model else "  ") + m for m in models]
    await reply(update, "Models with tool support:\n" + "\n".join(lines) + "\n\nSwitch: /model <name>")


async def on_reset(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    history.clear()
    await reply(update, "Conversation cleared.")


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.effective_message.text
    await context.bot.send_chat_action(CHAT_ID, ChatAction.TYPING)
    try:
        answer = await agent.chat(history, text)
    except Exception as e:
        log.exception("chat failed")
        await reply(update, f"Error: {e}")
        return
    history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": answer}])
    del history[: -HISTORY_TURNS * 2]
    await reply(update, answer)


async def remind(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(ZoneInfo(TZ))
    ok, events = await agent.call(
        "list_events", {"start": now.isoformat(), "end": (now + timedelta(minutes=REMIND_MINUTES)).isoformat()}
    )
    if not ok:
        log.warning("reminder check failed: %s", events)
        return
    for e in events:
        key = f"{e['id']}@{e['start']}"  # an event moved to a new time is announced again
        # list_events also returns events already running; only announce ones still ahead.
        if "T" not in e["start"] or key in announced or datetime.fromisoformat(e["start"]) < now:
            continue
        announced.add(key)
        minutes = round((datetime.fromisoformat(e["start"]) - now).total_seconds() / 60)
        text = f"⏰ {e['title']} in {minutes} min" if minutes else f"⏰ {e['title']} now"
        if e.get("description"):
            text += f"\n{e['description']}"
        await context.bot.send_message(CHAT_ID, text)


async def main() -> None:
    global agent
    async with Agent(os.getenv("OLLAMA_MODEL", "gemma4:12b")) as agent:
        app = Application.builder().token(TOKEN).build()
        only_me = filters.Chat(chat_id=CHAT_ID)  # everyone else is ignored: the bot edits your calendar
        app.add_handler(CommandHandler("start", on_start, only_me))
        app.add_handler(CommandHandler("today", on_today, only_me))
        app.add_handler(CommandHandler("model", on_model, only_me))
        app.add_handler(CommandHandler("reset", on_reset, only_me))
        app.add_handler(MessageHandler(only_me & filters.TEXT & ~filters.COMMAND, on_text))
        app.job_queue.run_repeating(remind, interval=60, first=5)

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)

        async with app:
            await app.start()
            await app.updater.start_polling()
            log.info("bot running with model %s", agent.model)
            await stop.wait()
            await app.updater.stop()
            await app.stop()


if __name__ == "__main__":
    asyncio.run(main())
