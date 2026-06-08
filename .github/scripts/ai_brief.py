#!/usr/bin/env python3
"""AI Brief — scheduled research-and-email routine.

Runs twice daily (Midday 13:00 and Evening 19:00 Asia/Amman).
Searches for AI industry news, compiles a structured email, and sends it
via Gmail to rami@trilot.com.

Required environment variables:
    ANTHROPIC_API_KEY   — Anthropic API key
    BRAVE_API_KEY       — Brave Search API key (https://api.search.brave.com)
    GMAIL_CLIENT_ID     — Google OAuth2 client ID
    GMAIL_CLIENT_SECRET — Google OAuth2 client secret
    GMAIL_REFRESH_TOKEN — Gmail OAuth2 refresh token (gmail.send scope)
    FORCE_SLOT          — Optional: "midday" or "evening" to override auto-detect
"""

import base64
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from email.mime.text import MIMEText

import anthropic
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

# ── Constants ────────────────────────────────────────────────────────────────

AMMAN = timezone(timedelta(hours=3))   # Asia/Amman — no DST
RECIPIENT = "rami@trilot.com"
MODEL = "claude-opus-4-8-20251201"
MAX_SEARCH_CALLS = 15

ROUTINE_PROMPT = """\
You are an AI industry research agent running a scheduled brief.

SLOT: {slot}
LOOKBACK WINDOW: {window}
TODAY'S DATE: {today}

Your task has three steps. Complete all three before stopping.

━━━ STEP 1 — RESEARCH (use web_search aggressively, restrict results to the lookback window above) ━━━

A) News and updates from:
   - Anthropic — Claude models, Claude Code, Claude.ai, API, pricing, new features
   - OpenAI — GPT models, ChatGPT, Sora, API, agents, DevDay-style announcements
   - Google — Gemini models, AI Studio, Vertex AI, image generation
   - Any newly launched, newly funded, or newly viral AI company, model, tool, or product

B) X.com (Twitter) intel within the lookback window:
   - Power-user tips, prompt techniques, workflow hacks for Claude, ChatGPT, Gemini
   - Notable posts from @AnthropicAI, @OpenAI, @GoogleAI, @GeminiApp, @sama, @demishassabis
   - Trending threads on AI image generation, AI video tools, and AI agent workflows

━━━ STEP 2 — COMPILE into a single email with EXACTLY this structure ━━━

Subject: {subject_line}

⭐ Read this first — [single most important item in one line]

🔥 Top Stories
[3–5 items, one short paragraph each with source link]

Anthropic Updates
[bullet list with source links; "No significant updates in this window" if nothing notable]

OpenAI Updates
[bullet list with source links; "No significant updates in this window" if nothing notable]

Google / Gemini Updates
[bullet list with source links; "No significant updates in this window" if nothing notable]

New AI Companies & Launches
[bullet list with source links; "No significant updates in this window" if nothing notable]

🐦 X.com Tips & Threads
[3–5 items with direct tweet links where available]

━━━ STEP 3 — OUTPUT RULES ━━━

- Output ONLY the email content (starting with "Subject: ...")
- Every claim must link to its source URL
- If a section has nothing notable, write exactly: "No significant updates in this window"
- Total body under 800 words
- No "as an AI" preambles, no closing sign-off, no meta-commentary
- Do not pad thin sections
"""

WEB_SEARCH_TOOL = {
    "name": "web_search",
    "description": (
        "Search the web for current information. Use this aggressively to find "
        "the latest AI news, announcements, and X.com posts within the lookback window."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query string",
            }
        },
        "required": ["query"],
    },
}

# ── Slot detection ────────────────────────────────────────────────────────────

def detect_slot() -> tuple[str, str]:
    """Return (slot_name, window_description) based on current Amman time."""
    forced = os.environ.get("FORCE_SLOT", "").strip().lower()
    if forced in ("midday", "evening"):
        slot = forced
    else:
        hour = datetime.now(AMMAN).hour
        slot = "midday" if 12 <= hour < 15 else "evening"

    if slot == "midday":
        return "MIDDAY", "last 12 hours (since 01:00 today Amman time)"
    return "EVENING", "last 6 hours (since 13:00 today Amman time)"


# ── Web search (Brave) ────────────────────────────────────────────────────────

def brave_search(query: str, count: int = 6) -> str:
    """Execute a Brave web search and return formatted results."""
    try:
        r = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": count},
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": os.environ["BRAVE_API_KEY"],
            },
            timeout=15,
        )
        r.raise_for_status()
        results = r.json().get("web", {}).get("results", [])
        if not results:
            return "No results found."
        lines = []
        for item in results:
            lines.append(f"Title: {item.get('title', '')}")
            lines.append(f"URL: {item.get('url', '')}")
            lines.append(f"Snippet: {item.get('description', '')}")
            lines.append("")
        return "\n".join(lines)
    except Exception as exc:
        return f"Search error: {exc}"


# ── Anthropic agentic loop ────────────────────────────────────────────────────

def run_claude(prompt: str) -> str:
    """Run Claude with web_search tool in an agentic loop; return final text."""
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    messages = [{"role": "user", "content": prompt}]
    search_calls = 0

    while True:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=4096,
            tools=[WEB_SEARCH_TOOL],
            messages=messages,
        )

        # Collect tool_use blocks
        tool_uses = [b for b in resp.content if b.type == "tool_use"]

        messages.append({"role": "assistant", "content": resp.content})

        if resp.stop_reason == "end_turn" or not tool_uses:
            break

        # Execute searches and return results
        tool_results = []
        for tu in tool_uses:
            if search_calls >= MAX_SEARCH_CALLS:
                result = "Search limit reached."
            else:
                query = tu.input.get("query", "")
                print(f"  [search] {query}", flush=True)
                result = brave_search(query)
                search_calls += 1
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": result,
            })

        messages.append({"role": "user", "content": tool_results})

    # Extract final text
    return "".join(
        b.text for b in resp.content if hasattr(b, "text") and b.type == "text"
    )


# ── Gmail sender ──────────────────────────────────────────────────────────────

def gmail_send(subject: str, body: str) -> None:
    """Send a plain-text email via Gmail API using OAuth2 refresh token."""
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GMAIL_REFRESH_TOKEN"],
        client_id=os.environ["GMAIL_CLIENT_ID"],
        client_secret=os.environ["GMAIL_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/gmail.send"],
    )
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    msg = MIMEText(body, "plain", "utf-8")
    msg["to"] = RECIPIENT
    msg["subject"] = subject
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    service.users().messages().send(userId="me", body={"raw": raw}).execute()
    print(f"Email sent to {RECIPIENT}: {subject}")


# ── Entrypoint ────────────────────────────────────────────────────────────────

def main() -> None:
    slot, window = detect_slot()
    today = datetime.now(AMMAN).strftime("%d %b %Y")
    label = "Midday" if slot == "MIDDAY" else "Evening"
    subject_line = f"AI Brief — {label} — {today}"

    prompt = ROUTINE_PROMPT.format(
        slot=slot,
        window=window,
        today=today,
        subject_line=subject_line,
    )

    print(f"Running AI Brief [{slot}] for {today} ...", flush=True)
    output = run_claude(prompt)

    # Extract subject and body from Claude's output
    m = re.match(r"Subject:\s*(.+)", output)
    if m:
        subject = m.group(1).strip()
        body = output[m.end():].lstrip("\n").strip()
    else:
        subject = subject_line
        body = output.strip()

    gmail_send(subject, body)


if __name__ == "__main__":
    main()
