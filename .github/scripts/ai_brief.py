#!/usr/bin/env python3
"""
AI Brief — Scheduled AI industry news digest.
Runs twice daily: 13:00 Amman (midday) and 19:00 Amman (evening).
Uses Claude Opus 4.7 with web search and Gmail tools.
"""

import os
import json
import datetime
import base64
import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pytz
import requests
import anthropic
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

AMMAN_TZ = pytz.timezone("Asia/Amman")
RECIPIENT = "rami@trilot.com"

SYSTEM_PROMPT = """\
You are an AI industry research agent that compiles a concise news brief twice a day.

Rules you must follow for every run:
- Every factual claim must include a source URL as a markdown hyperlink.
- If a section has nothing notable in the window, write exactly: "No significant updates in this window."
- Total email body must stay under 800 words.
- No "As an AI..." preambles. No closing sign-off.
- Do not repeat items already covered in the previous run's window (infer this from the time boundaries).
- Use plain markdown or light HTML — no images, no heavy formatting.
"""

BRIEF_PROMPT = """\
You are running the {slot_upper} run of AI Brief on {date_str} at {time_str} Amman time.
Lookback window: {lookback_desc}.

STEP 1 — Research (use web_search aggressively, restrict searches to the lookback window):

A) News and updates from:
   - Anthropic — Claude models, Claude Code, Claude.ai, API, pricing, new features
   - OpenAI — GPT models, ChatGPT, Sora, API, agents, DevDay-style announcements
   - Google — Gemini models, AI Studio, Vertex AI, image/video generation
   - Any newly launched, newly funded, or newly viral AI company, model, tool, or product

B) X.com (Twitter) intel within the lookback window:
   - Power-user tips, prompt techniques, workflow hacks for Claude, ChatGPT, Gemini
   - Notable posts from @AnthropicAI, @OpenAI, @GoogleAI, @GeminiApp, @sama, @demishassabis
   - Trending threads on AI image generation, AI video tools, and AI agent workflows

STEP 2 — Compile into an email with this exact structure:

Subject line:
  - Midday run: "AI Brief — Midday — {date_str}"
  - Evening run: "AI Brief — Evening — {date_str}"

Body sections (clear headers, no marketing fluff):
1. 🔥 Top 3-5 stories — one short paragraph each, with source link
2. Anthropic updates
3. OpenAI updates
4. Google / Gemini updates
5. New AI companies & launches
6. 🐦 X.com tips & threads — 3-5 items with direct tweet links
7. ⭐ Read this first — the single most important item in one line

STEP 3 — Call send_email with the compiled subject and body.
   - To: {recipient}
   - Plain text or light HTML, no images.

Constraints:
- Under 800 words total body.
- Source link required for every claim.
- "No significant updates in this window." for empty sections.
"""


def get_run_slot():
    force = os.environ.get("FORCE_SLOT", "").strip().lower()
    if force in ("midday", "evening"):
        slot = force
    else:
        hour = datetime.datetime.now(AMMAN_TZ).hour
        slot = "evening" if 18 <= hour < 21 else "midday"

    if slot == "midday":
        return slot, "last 12 hours (since 01:00 Amman time today)"
    return slot, "last 6 hours (since 13:00 Amman time today)"


def brave_search(query: str) -> str:
    api_key = os.environ.get("BRAVE_SEARCH_API_KEY", "")
    if not api_key:
        return "Web search unavailable: BRAVE_SEARCH_API_KEY not set."
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "X-Subscription-Token": api_key,
    }
    params = {"q": query, "count": 10, "freshness": "pd"}
    try:
        resp = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers=headers,
            params=params,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        results = data.get("web", {}).get("results", [])
        lines = []
        for r in results:
            lines.append(
                f"Title: {r.get('title', '')}\n"
                f"URL: {r.get('url', '')}\n"
                f"Snippet: {r.get('description', '')}\n"
            )
        return "\n".join(lines) if lines else "No results found."
    except Exception as exc:
        return f"Search error: {exc}"


def build_gmail_service():
    client_id = os.environ["GMAIL_CLIENT_ID"]
    client_secret = os.environ["GMAIL_CLIENT_SECRET"]
    refresh_token = os.environ["GMAIL_REFRESH_TOKEN"]

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/gmail.send"],
    )
    creds.refresh(Request())
    return build("gmail", "v1", credentials=creds)


def gmail_send(service, subject: str, body: str):
    sender = os.environ["GMAIL_SENDER"]
    is_html = bool(re.search(r"<[a-z][\s\S]*>", body, re.IGNORECASE))

    msg = MIMEMultipart("alternative")
    msg["From"] = sender
    msg["To"] = RECIPIENT
    msg["Subject"] = subject

    if is_html:
        msg.attach(MIMEText(body, "html"))
    else:
        msg.attach(MIMEText(body, "plain"))

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    service.users().messages().send(userId="me", body={"raw": raw}).execute()
    print(f"Email sent to {RECIPIENT}: {subject}")


def run():
    slot, lookback_desc = get_run_slot()
    now_amman = datetime.datetime.now(AMMAN_TZ)
    date_str = now_amman.strftime("%d %b %Y")
    time_str = now_amman.strftime("%H:%M")

    prompt = BRIEF_PROMPT.format(
        slot_upper=slot.upper(),
        date_str=date_str,
        time_str=time_str,
        lookback_desc=lookback_desc,
        recipient=RECIPIENT,
    )

    tools = [
        {
            "name": "web_search",
            "description": (
                "Search the web for current news and information. "
                "Call this multiple times with specific queries."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query string",
                    }
                },
                "required": ["query"],
            },
        },
        {
            "name": "send_email",
            "description": "Send the compiled AI Brief email to the recipient.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "subject": {
                        "type": "string",
                        "description": "Email subject line",
                    },
                    "body": {
                        "type": "string",
                        "description": "Email body — plain text or light HTML, under 800 words.",
                    },
                },
                "required": ["subject", "body"],
            },
        },
    ]

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    gmail = build_gmail_service()

    messages = [{"role": "user", "content": prompt}]

    while True:
        response = client.messages.create(
            model="claude-opus-4-7",
            max_tokens=4096,
            system=[
                {
                    "type": "text",
                    "text": SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            tools=tools,
            messages=messages,
        )

        if response.stop_reason == "end_turn":
            print("Run complete.")
            break

        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            if block.name == "web_search":
                result = brave_search(block.input["query"])
                print(f"[search] {block.input['query'][:80]}")
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    }
                )
            elif block.name == "send_email":
                gmail_send(gmail, block.input["subject"], block.input["body"])
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": "Email sent successfully.",
                    }
                )

        if not tool_results:
            break

        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": tool_results})


if __name__ == "__main__":
    run()
