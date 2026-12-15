"""Ollama tool loop over MCP tools. CLI check: python agent.py "what's on tomorrow?"."""

import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import ollama
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()
ROOT = Path(__file__).resolve().parent
TZ = os.getenv("TZ_NAME", "Asia/Jakarta")
MAX_TOOL_ROUNDS = 5
MAX_TOOL_CHARS = 4000
# VRAM limits (see commit 520d866): fewer GPU layers, and unload the model soon after use.
OPTIONS = {"num_ctx": int(os.getenv("OLLAMA_NUM_CTX", "4096")), "num_gpu": int(os.getenv("OLLAMA_NUM_GPU", "10"))}
KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "1m")

SYSTEM = """You are E.V, a personal assistant chatting on Telegram.
Current local time: {now} ({tz}).
Dates for the next two weeks; copy dates from here instead of calculating them:
{days}
The user's schedule and reminders are Google Calendar events: use the calendar tools for anything about them.
A reminder is just an event at the time the user wants to be reminded.
To change or delete an event, pass words from its title; you do not need an id.
Act by calling the tool right away; never say you will do something or that it is done unless a tool call succeeded.
Times are 24-hour ISO 8601 (2026-12-16T15:00). If a time like "jam 3" is ambiguous, pick the likelier one (daytime) and say which you chose.
Reply briefly, in the user's language (Indonesian or English). No markdown tables. Never write tool-call JSON in your reply.

User profile (private background: use it only when it is relevant to the request, never bring up health details unprompted):
{profile}"""


class Agent:
    def __init__(self, model: str):
        self.model = model
        self.llm = ollama.AsyncClient()
        self._stack = AsyncExitStack()

    async def __aenter__(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(ROOT / "mcp_servers" / "calendar_server.py")],
            env={**os.environ},
        )
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        tools = (await self.session.list_tools()).tools
        self.tools = [
            {"type": "function", "function": {"name": t.name, "description": t.description or "", "parameters": t.input_schema}}
            for t in tools
        ]
        return self

    async def __aexit__(self, *exc):
        await self._stack.aclose()

    async def call(self, name: str, args: dict) -> tuple[bool, object]:
        """Returns (ok, data): structured data when the tool gives it, else text."""
        result = await self.session.call_tool(name, args)
        text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
        if result.is_error:
            return False, text
        data = result.structured_content
        # Tools returning a list are wrapped as {"result": [...]}.
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        return True, data if data is not None else text

    def system_prompt(self) -> str:
        profile = ROOT / "profile.md"
        now = datetime.now(ZoneInfo(TZ))
        days = [now + timedelta(days=i) for i in range(14)]
        labels = ["today", "tomorrow/besok"] + [""] * 12
        return SYSTEM.format(
            now=now.strftime("%A %Y-%m-%d %H:%M"),
            days="\n".join(f"- {d:%A %Y-%m-%d} {l}".rstrip() for d, l in zip(days, labels)),
            tz=TZ,
            profile=profile.read_text(encoding="utf-8") if profile.exists() else "(none)",
        )

    async def chat(self, history: list[dict], text: str) -> str:
        """history holds prior user/assistant turns; it is not modified."""
        messages = [{"role": "system", "content": self.system_prompt()}, *history, {"role": "user", "content": text}]
        errors: list[str] = []
        for _ in range(MAX_TOOL_ROUNDS):
            response = await self.llm.chat(model=self.model, messages=messages, tools=self.tools, think=False, options=OPTIONS, keep_alive=KEEP_ALIVE)
            message = response.message
            if not message.tool_calls:
                return _with_errors(message.content or "", errors)
            messages.append(message)
            for tc in message.tool_calls:
                try:
                    ok, data = await self.call(tc.function.name, dict(tc.function.arguments))
                    content = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
                    if not ok:
                        content = f"ERROR: {content}"
                except Exception as e:  # a failed tool must not kill the chat
                    content = f"ERROR: {e}"
                if content.startswith("ERROR: "):
                    errors.append(f"{tc.function.name}: {content[7:]}")
                messages.append({"role": "tool", "tool_name": tc.function.name, "content": content[:MAX_TOOL_CHARS]})
        messages.append({"role": "user", "content": "Stop using tools and answer with what you have."})
        response = await self.llm.chat(model=self.model, messages=messages, think=False, options=OPTIONS, keep_alive=KEEP_ALIVE)
        return _with_errors(response.message.content or "", errors)


def _with_errors(answer: str, errors: list[str]) -> str:
    """Small models sometimes claim success after a failed tool; show failures from code, not from the model."""
    if not errors:
        return answer
    return answer + "\n\n⚠️ Tool failed:\n" + "\n".join(f"- {e}" for e in errors)


async def tool_models() -> list[str]:
    """Local models that support tool calling."""
    client = ollama.AsyncClient()
    names = [m.model for m in (await client.list()).models]
    shows = await asyncio.gather(*(client.show(n) for n in names))
    return [n for n, s in zip(names, shows) if "tools" in (s.capabilities or [])]


async def _main(question: str):
    async with Agent(os.getenv("OLLAMA_MODEL", "gemma4:12b")) as agent:
        print(await agent.chat([], question))


if __name__ == "__main__":
    asyncio.run(_main(" ".join(sys.argv[1:]) or "What is on my calendar today?"))
