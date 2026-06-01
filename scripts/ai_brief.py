#!/usr/bin/env python3
"""
AI Brief - Scheduled research and email digest.
Determines Midday vs Evening slot from UTC time (or SLOT_OVERRIDE env var).
  Midday  : 10:00 UTC  =  13:00 Asia/Amman (UTC+3)
  Evening : 16:00 UTC  =  19:00 Asia/Amman (UTC+3)
"""

import json
import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
from duckduckgo_search import DDGS

RECIPIENT = "rami@trilot.com"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def web_search(query: str, max_results: int = 6) -> list[dict]:
    with DDGS() as ddgs:
        return list(ddgs.text(query, max_results=max_results))


def determine_slot() -> tuple[str, int]:
    """Return (slot_label, lookback_hours)."""
    override = os.environ.get("SLOT_OVERRIDE", "").strip().upper()
    if override in ("MIDDAY", "EVENING"):
        return override, 12 if override == "MIDDAY" else 6
    utc_hour = datetime.now(timezone.utc).hour
    if 9 <= utc_hour < 14:
        return "MIDDAY", 12
    return "EVENING", 6


# ---------------------------------------------------------------------------
# Research + compilation via Claude (agentic tool-use loop)
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "web_search",
        "description": (
            "Search the web for recent AI news, blog posts, tweets, and product launches. "
            "Use multiple targeted queries to cover different sources. "
            "Returns a list of {title, href, body} objects."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 6},
            },
            "required": ["query"],
        },
    }
]

SYSTEM = """You are an AI industry research agent compiling a concise briefing email.
You have a web_search tool — call it as many times as needed across different queries to gather real, fresh information.

Output format (plain text, no markdown headers beyond the emoji bullets below):

⭐ Read this first
[Single most important item, one line, with source link]

🔥 Top Stories
[3-5 items, one short paragraph each, with source link]

Anthropic Updates
[bullet points with links; "No significant updates in this window" if nothing new]

OpenAI Updates
[same]

Google / Gemini Updates
[same]

New AI Companies & Launches
[same]

🐦 X.com Tips & Threads
[3-5 items with direct tweet or thread links; summarise the tip in one sentence]

Rules:
- Every factual claim links to its source (bare URL is fine)
- If a section has nothing notable, write exactly: No significant updates in this window
- Total body under 800 words
- No "As an AI" preambles, no greeting, no sign-off
"""


def research_and_compile(slot: str, lookback_hours: int, date_str: str) -> str:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    user_msg = (
        f"This is the {slot} run. Today: {date_str}. Lookback window: last {lookback_hours} hours.\n\n"
        "Research and compile the AI Brief covering:\n"
        "A) News from Anthropic (Claude models, Claude Code, claude.ai, API, pricing, features), "
        "OpenAI (GPT models, ChatGPT, Sora, API, agents), "
        "Google (Gemini models, AI Studio, Vertex AI, image generation), "
        "and any newly launched / newly funded / newly viral AI company, model, tool, or product.\n"
        "B) X.com intel: power-user tips and prompt techniques for Claude/ChatGPT/Gemini; "
        "notable posts from @AnthropicAI @OpenAI @GoogleAI @GeminiApp @sama @demishassabis; "
        "trending threads on AI image generation, AI video tools, and AI agent workflows.\n\n"
        f"Search aggressively — run at least 6 different queries targeting the last {lookback_hours} hours."
    )

    messages = [{"role": "user", "content": user_msg}]

    while True:
        response = client.messages.create(
            model="claude-opus-4-8",
            max_tokens=4096,
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
        )

        if response.stop_reason == "tool_use":
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    results = web_search(
                        block.input["query"],
                        block.input.get("max_results", 6),
                    )
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": json.dumps(results, ensure_ascii=False),
                        }
                    )
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": tool_results})

        elif response.stop_reason == "end_turn":
            for block in response.content:
                if hasattr(block, "text"):
                    return block.text
            break

    return "(No content generated)"


# ---------------------------------------------------------------------------
# Email delivery
# ---------------------------------------------------------------------------

def send_email(subject: str, body: str) -> None:
    gmail_from = os.environ["GMAIL_FROM"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_from
    msg["To"] = RECIPIENT
    msg.attach(MIMEText(body, "plain", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_from, app_password)
        server.sendmail(gmail_from, RECIPIENT, msg.as_string())

    print(f"✓ Sent: {subject}  →  {RECIPIENT}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    slot, lookback_hours = determine_slot()
    date_str = datetime.now(timezone.utc).strftime("%d %b %Y")
    label = "Midday" if slot == "MIDDAY" else "Evening"
    subject = f"AI Brief — {label} — {date_str}"

    print(f"Running {slot} brief (lookback {lookback_hours}h) …")
    body = research_and_compile(slot, lookback_hours, date_str)
    send_email(subject, body)
