# E.V — personal assistant on Telegram

Chat with a local Ollama model on Telegram. It reads and edits your Google Calendar through an MCP server, and the bot sends you a Telegram message before each event.

```
Telegram ─► bot.py ─► agent.py ─► Ollama (local model with tool support)
              │           └─► MCP (stdio) ─► mcp_servers/calendar_server.py ─► Google Calendar
              └─ reminder job, every 60s (no AI) ─┘
```

- **The AI** turns loose sentences ("besok jam 3 ingetin aku meeting sama Andi", "move the dentist to Friday", "when am I busy this week?") into calendar tool calls.
- **Reminders** are plain calendar events. Every 60 seconds the bot checks for events starting in the next `REMIND_MINUTES_BEFORE` minutes and messages you. This part uses no model, so a slow or wrong model can't break reminders.
- If a tool fails, the bot adds the real error under the reply, because small models sometimes claim they succeeded.
- `profile.md` (git-ignored) is added to the system prompt when it exists.

## Setup

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

1. **Telegram:** create a bot with @BotFather and put the token in `TELEGRAM_TOKEN`. Send your bot a message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `message.chat.id` into `TELEGRAM_CHAT_ID`. The bot ignores every other chat.
2. **Google Calendar:** in Google Cloud Console, enable the Google Calendar API and create an OAuth client of type *Desktop app*. Download it as `credentials.json` into this folder, add yourself as a test user on the OAuth consent screen, then run:
   ```bash
   python mcp_servers/calendar_server.py --login
   ```
   This writes `token.json`.
3. **Check:** run `python agent.py "what's on tomorrow?"` and `python -m unittest discover tests`.
4. **Run:** `python bot.py`. To start it at boot, see `deploy/ev-bot.service`.

## Telegram commands

| Command | |
|---|---|
| `/today` | Today's events, read directly with no AI |
| `/model [name]` | List local models with tool support, or switch to one |
| `/reset` | Clear the conversation history |

Any other text goes to the AI.

## Calendar MCP tools

`list_events(start, end)`, `create_event(title, start, end?, description?)`, `update_event(event, date?, new_title?, start?, end?, description?)` and `delete_event(event, date?)`. `update_event` and `delete_event` find the event by words from its title, so the model never handles IDs. If several events match, the error lists them and the model asks you which one. Times are ISO 8601; times without a zone use `TZ_NAME`, and `update_event` also accepts a bare `HH:MM`. To inspect the server: `mcp dev mcp_servers/calendar_server.py`.

## Models

Only models whose `ollama show` lists `tools` are offered, and the default is `gemma4:12b`. In a 5-turn local test (create, create on "Friday", move, "what's on this week", cancel), gemma4:12b got every turn right. `llama3.1` sometimes dropped arguments, and `qwen3.5:9b` once broke Ollama's tool-call parser (HTTP 500). If a tool fails, the bot shows the real error under the reply anyway.
