#!/usr/bin/env python3
"""
AI Brief -- scheduled AI industry newsletter agent.

Runs twice daily (midday 13:00 and evening 19:00 Asia/Amman = UTC+3).
Searches for AI news, compiles it with Claude, and sends via Gmail SMTP.

Required secrets (GitHub -> Settings -> Secrets and variables -> Actions):
  ANTHROPIC_API_KEY   -- https://console.anthropic.com/
  BRAVE_API_KEY       -- https://api.search.brave.com/  (web search)
  GMAIL_USER          -- sender Gmail address
  GMAIL_APP_PASSWORD  -- Gmail App Password (not your account password)
                         https://myaccount.google.com/apppasswords
  RECIPIENT_EMAIL     -- set to rami@trilot.com in the workflow
"""

import json
import os
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
import requests

# -- Configuration -------------------------------------------------------------

AMAN_TZ = timezone(timedelta(hours=3))
RECIPIENT = os.environ.get("RECIPIENT_EMAIL", "rami@trilot.com")
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
BRAVE_API_KEY = os.environ.get("BRAVE_API_KEY", "")
GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
FORCE_SLOT = os.environ.get("FORCE_SLOT", "").strip().lower()

# -- Slot detection ------------------------------------------------------------


def get_slot() -> tuple[str, str, str]:
    """Return (slot_key, slot_label, lookback_description) based on Amman time."""
    if FORCE_SLOT in ("midday", "evening"):
        slot = FORCE_SLOT
    else:
        hour = datetime.now(AMAN_TZ).hour
        if 12 <= hour < 15:
            slot = "midday"
        elif 18 <= hour < 21:
            slot = "evening"
        else:
            slot = "midday"  # default for off-schedule manual runs

    if slot == "midday":
        return "midday", "Midday", "last 12 hours (since 01:00 Amman time)"
    return "evening", "Evening", "last 6 hours (since 13:00 Amman time)"


# -- Web search via Brave ------------------------------------------------------


def brave_search(query: str, count: int = 6) -> list[dict]:
    """Search using Brave Search API."""
    if not BRAVE_API_KEY:
        print(f"[WARN] BRAVE_API_KEY not set -- skipping: {query}", file=sys.stderr)
        return []
    try:
        resp = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": BRAVE_API_KEY,
            },
            params={"q": query, "count": count, "freshness": "pd"},
            timeout=12,
        )
        resp.raise_for_status()
        results = resp.json().get("web", {}).get("results", [])
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "description": r.get("description", "")}
            for r in results
        ]
    except Exception as exc:
        print(f"[WARN] Brave search failed for '{query}': {exc}", file=sys.stderr)
        return []


def gather_research(slot: str, lookback: str) -> str:
    """Run all search queries and return a concatenated research blob."""
    month_year = datetime.now(AMAN_TZ).strftime("%B %Y")
    queries = [
        f"Anthropic Claude news {month_year}",
        f"Claude Code updates {month_year}",
        f"OpenAI GPT ChatGPT news announcements {month_year}",
        f"Google Gemini Vertex AI updates {month_year}",
        f"new AI company launch funding viral {month_year}",
        "AI image generation video tools trending site:x.com OR site:twitter.com",
        "Claude ChatGPT Gemini power user tips prompt hacks site:x.com",
        "AnthropicAI OpenAI GoogleAI latest announcements",
    ]
    sections = []
    for q in queries:
        hits = brave_search(q)
        if not hits:
            continue
        block = [f"### Search: {q}"]
        for h in hits:
            block.append(f"- [{h['title']}]({h['url']})\n  {h['description']}")
        sections.append("\n".join(block))
    return "\n\n".join(sections) if sections else "No search results available."


# -- Claude compilation --------------------------------------------------------

SYSTEM_PROMPT = """\
You are compiling the 'AI Brief' email newsletter. Write clean, informative HTML.
Rules:
- Every factual claim must include an inline hyperlink to its source.
- If a section has nothing notable, write exactly: No significant updates in this window.
- Total body under 800 words.
- No 'as an AI' preambles. No closing sign-off. No marketing fluff.
- Use the exact section structure provided.
"""

EMAIL_TEMPLATE = """\
<html><head><meta charset="UTF-8"><style>
body{{font-family:Arial,sans-serif;font-size:14px;line-height:1.6;color:#1a1a1a;max-width:680px;margin:0 auto;padding:20px}}
h2{{font-size:15px;border-bottom:2px solid #333;padding-bottom:3px;margin-top:26px}}
a{{color:#1a73e8}}p{{margin:5px 0}}
ul{{margin:5px 0;padding-left:20px}}li{{margin-bottom:5px}}
.star{{background:#e8f5e9;border-left:4px solid #2e7d32;padding:8px 12px;font-weight:bold}}
</style></head><body>
<p><strong>AI Brief -- {label} -- {date}</strong>&nbsp;|&nbsp;Window: {lookback}</p><hr>
{{BODY}}
</body></html>"""


def compile_email(slot: str, label: str, lookback: str, research: str) -> tuple[str, str]:
    """Call Claude to compile the research into a formatted HTML email."""
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    today = datetime.now(AMAN_TZ).strftime("%d %b %Y")
    subject = f"AI Brief -- {label} -- {today}"

    user_prompt = f"""\
Slot: {label} run. Lookback window: {lookback}. Today: {today}.

Research gathered:
{research}

Produce the HTML body for the AI Brief email with these exact sections (use <h2> headers):
1. Top 3-5 Stories -- one short paragraph each with source link
2. Anthropic Updates
3. OpenAI Updates
4. Google / Gemini Updates
5. New AI Companies & Launches
6. X.com Tips & Threads -- 3-5 items with links
7. Read This First -- the single most important item in one sentence

Return ONLY a JSON object: {{"html_body": "<h2>...</h2>..."}}
No markdown fences, no extra keys."""

    msg = client.messages.create(
        model="claude-opus-4-7",
        max_tokens=4096,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
    )
    raw = msg.content[0].text.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.rsplit("```", 1)[0]

    body_html = json.loads(raw)["html_body"]
    full_html = EMAIL_TEMPLATE.format(label=label, date=today, lookback=lookback).replace("{BODY}", body_html)
    return subject, full_html


# -- Gmail send ----------------------------------------------------------------


def send_email(subject: str, html: str) -> None:
    """Send via Gmail SMTP SSL using an App Password."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = GMAIL_USER
    msg["To"] = RECIPIENT
    msg.attach(MIMEText(html, "html", "utf-8"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_USER, [RECIPIENT], msg.as_string())


# -- Entry point ---------------------------------------------------------------


def main() -> None:
    slot, label, lookback = get_slot()
    print(f"Slot: {label} | Lookback: {lookback}")
    print("Gathering research via web search...")
    research = gather_research(slot, lookback)
    print("Compiling email with Claude Opus 4.7...")
    subject, html = compile_email(slot, label, lookback, research)
    print(f"Sending: {subject} -> {RECIPIENT}")
    send_email(subject, html)
    print("Done.")


if __name__ == "__main__":
    main()
