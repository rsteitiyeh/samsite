#!/usr/bin/env python3
"""
AI Brief — scheduled research + email agent.
Runs at 13:00 (Midday) and 19:00 (Evening) Asia/Amman time via GitHub Actions.

Required environment variables (GitHub Secrets):
  ANTHROPIC_API_KEY   — Anthropic API key
  TAVILY_API_KEY      — Tavily Search API key (https://app.tavily.com)
  GMAIL_USER          — sender Gmail address (e.g. you@gmail.com)
  GMAIL_APP_PASSWORD  — Gmail App Password (not your account password)
                        Generate at: https://myaccount.google.com/apppasswords
  TO_EMAIL            — recipient address (default: rami@trilot.com)
"""

import os
import json
import datetime
import smtplib
import requests
import anthropic
import pytz
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

AMMAN_TZ = pytz.timezone("Asia/Amman")
TO_EMAIL = os.environ.get("TO_EMAIL", "rami@trilot.com")


# ---------------------------------------------------------------------------
# Web search via Tavily
# ---------------------------------------------------------------------------

def search_web(query: str, max_results: int = 5) -> str:
    api_key = os.environ.get("TAVILY_API_KEY", "")
    if not api_key:
        return f"[web_search unavailable — TAVILY_API_KEY not set] Query: {query}"
    url = "https://api.tavily.com/search"
    payload = {
        "api_key": api_key,
        "query": query,
        "search_depth": "advanced",
        "topic": "news",
        "max_results": max_results,
    }
    try:
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        return f"[search error: {e}]"

    results = data.get("results", [])
    lines = []
    for r in results:
        lines.append(
            f"Title: {r.get('title', '')}\n"
            f"URL: {r.get('url', '')}\n"
            f"Published: {r.get('published_date', 'unknown')}\n"
            f"Content: {r.get('content', '')[:600]}\n"
        )
    return "\n---\n".join(lines) if lines else "No results found."


# ---------------------------------------------------------------------------
# Run-slot detection
# ---------------------------------------------------------------------------

def get_run_slot() -> tuple[str, str]:
    """Return (slot, lookback_description) based on current Amman time."""
    override = os.environ.get("RUN_SLOT_OVERRIDE", "").strip().lower()
    if override in ("midday", "evening"):
        slot = override
    else:
        now = datetime.datetime.now(AMMAN_TZ)
        hour = now.hour
        if 12 <= hour < 15:
            slot = "midday"
        elif 18 <= hour < 21:
            slot = "evening"
        else:
            # Outside expected windows — default to midday
            slot = "midday"

    if slot == "midday":
        return "midday", "last 12 hours (since 01:00 today Amman time)"
    else:
        return "evening", "last 6 hours (since 13:00 today Amman time)"


# ---------------------------------------------------------------------------
# Gmail send
# ---------------------------------------------------------------------------

def send_email(subject: str, html_body: str) -> None:
    gmail_user = os.environ["GMAIL_USER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = TO_EMAIL

    # Plain-text fallback: strip HTML tags naively
    import re
    plain = re.sub(r"<[^>]+>", "", html_body).strip()
    msg.attach(MIMEText(plain, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, app_password)
        server.sendmail(gmail_user, [TO_EMAIL], msg.as_string())

    print(f"✓ Email sent → {TO_EMAIL} | Subject: {subject}")


# ---------------------------------------------------------------------------
# Main agent loop
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are an AI industry research agent producing the "AI Brief" newsletter.

You have access to the web_search tool. Use it aggressively — make at least 8 searches — to find news published within the lookback window.

Research these areas:
A) Anthropic — Claude models, Claude Code, Claude.ai, API, pricing, new features
B) OpenAI — GPT models, ChatGPT, Sora, API, agents, DevDay-style announcements
C) Google — Gemini models, AI Studio, Vertex AI, Nano Banana/image generation
D) Any newly launched, newly funded, or newly viral AI company, model, tool, or product
E) X.com/Twitter intel:
   - Power-user tips, prompt techniques, workflow hacks for Claude, ChatGPT, Gemini
   - Notable posts from @AnthropicAI, @OpenAI, @GoogleAI, @GeminiApp, @sama, @demishassabis
   - Trending threads on AI image generation, AI video, AI agent workflows

After researching, output ONLY valid HTML for the email body (no <html>/<body> wrappers) with this EXACT structure:

<h2>🔥 Top 3–5 Stories</h2>
[One short paragraph per story, each ending with a source link]

<h2>Anthropic Updates</h2>
[Bullet list with source links, or "No significant updates in this window"]

<h2>OpenAI Updates</h2>
[Bullet list with source links, or "No significant updates in this window"]

<h2>Google / Gemini Updates</h2>
[Bullet list with source links, or "No significant updates in this window"]

<h2>New AI Companies &amp; Launches</h2>
[Bullet list with source links, or "No significant updates in this window"]

<h2>🐦 X.com Tips &amp; Threads</h2>
[3–5 items with direct tweet URLs as hyperlinks]

<h2>⭐ Read This First</h2>
[Single sentence — the one most important item from this window]

Rules:
- Every claim must link to its source using <a href="URL">anchor text</a>
- No "as an AI" preambles, no closing sign-off
- Total body under 800 words
- Output ONLY the HTML content — nothing else
"""


def run_agent(slot: str, lookback: str, date_str: str) -> str:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    tools = [
        {
            "name": "web_search",
            "description": "Search the web for recent news and information. Always include the current year (2026) in queries for AI news.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query",
                    },
                },
                "required": ["query"],
            },
        }
    ]

    user_msg = (
        f"Compile the AI Brief for the {slot.upper()} run.\n"
        f"Today's date: {date_str}\n"
        f"Lookback window: {lookback}\n"
        f"Search for AI news published in the {lookback}. "
        f"Include the year 2026 in your search queries."
    )

    messages = [{"role": "user", "content": user_msg}]

    for _ in range(20):  # max tool-use iterations
        response = client.messages.create(
            model="claude-opus-4-7",
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            tools=tools,
            messages=messages,
        )

        if response.stop_reason == "end_turn":
            for block in response.content:
                if hasattr(block, "text"):
                    return block.text
            return ""

        if response.stop_reason == "tool_use":
            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for block in response.content:
                if block.type == "tool_use" and block.name == "web_search":
                    result = search_web(block.input["query"])
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result,
                        }
                    )
            if tool_results:
                messages.append({"role": "user", "content": tool_results})

    return "<p>Agent reached iteration limit without producing output.</p>"


def main() -> None:
    slot, lookback = get_run_slot()
    now_amman = datetime.datetime.now(AMMAN_TZ)
    date_str = now_amman.strftime("%d %b %Y")

    if slot == "midday":
        subject = f"AI Brief — Midday — {date_str}"
    else:
        subject = f"AI Brief — Evening — {date_str}"

    print(f"Running AI Brief | Slot: {slot} | Date: {date_str}")
    print(f"Lookback window: {lookback}")

    html_body = run_agent(slot, lookback, date_str)
    send_email(subject, html_body)


if __name__ == "__main__":
    main()
