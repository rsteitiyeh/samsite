#!/usr/bin/env python3
"""AI Brief — automated AI industry digest, twice daily.

Schedule (Asia/Amman, UTC+3, no DST):
  Midday  13:00  →  lookback: last 12 h (since 01:00 today)
  Evening 19:00  →  lookback: last  6 h (since 13:00 today)

Required env vars:
  ANTHROPIC_API_KEY      Claude API key
  GMAIL_USER             Gmail address to send from (e.g. you@gmail.com)
  GMAIL_APP_PASSWORD     Gmail App Password (not your login password)

Optional env vars:
  BRAVE_SEARCH_API_KEY   Brave Search API key for live web results
                         (if absent, Claude uses its training knowledge)
"""

import argparse
import json
import os
import smtplib
import sys
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
import requests

AMMAN_TZ   = timezone(timedelta(hours=3))
RECIPIENT  = "rami@trilot.com"
SENDER_NAME = "AI Brief"
MODEL       = "claude-opus-4-7"


def detect_slot(override: str | None) -> tuple[str, str]:
    """Return (slot, window_description). slot is 'midday' or 'evening'."""
    if override in ("midday", "evening"):
        slot = override
    else:
        hour = datetime.now(AMMAN_TZ).hour
        if 12 <= hour < 15:
            slot = "midday"
        elif 18 <= hour < 21:
            slot = "evening"
        else:
            slot = "midday"
            print(f"[warn] Current Amman hour={hour} is outside schedule windows; defaulting to midday")

    window = (
        "last 12 hours (since 01:00 today Amman time)"
        if slot == "midday"
        else "last 6 hours (since 13:00 today Amman time)"
    )
    return slot, window


def brave_search(query: str, api_key: str, count: int = 5) -> list[dict]:
    headers = {
        "Accept": "application/json",
        "X-Subscription-Token": api_key,
    }
    params = {"q": query, "count": count, "freshness": "pd"}
    r = requests.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers=headers, params=params, timeout=15,
    )
    r.raise_for_status()
    results = r.json().get("web", {}).get("results", [])
    return [
        {"title": x.get("title"), "url": x.get("url"), "snippet": x.get("description", "")}
        for x in results
    ]


def gather_search_results(brave_key: str, month_year: str) -> dict:
    queries = {
        "anthropic":  f"Anthropic Claude news {month_year}",
        "openai":     f"OpenAI GPT ChatGPT news {month_year}",
        "google":     f"Google Gemini AI updates {month_year}",
        "new_ai":     f"new AI companies startups models launched funded {month_year}",
        "xcom_tips":  f"site:x.com OR site:twitter.com AI Claude ChatGPT Gemini tips workflow {month_year}",
    }
    results = {}
    for key, q in queries.items():
        try:
            hits = brave_search(q, brave_key)
            results[key] = hits
            print(f"  search '{key}': {len(hits)} results")
        except Exception as exc:
            print(f"  search '{key}' failed: {exc}")
            results[key] = []
    return results


def compile_brief(slot: str, window: str, now: datetime, search_results: dict) -> tuple[str, str]:
    """Return (subject, html_body)."""
    date_str   = now.strftime("%d %b %Y")
    slot_label = "Midday" if slot == "midday" else "Evening"
    subject    = f"AI Brief — {slot_label} — {date_str}"

    search_block = (
        json.dumps(search_results, indent=2)
        if search_results
        else "(no live search data — use training knowledge for recent events)"
    )

    prompt = f"""You are compiling the AI Brief email for {date_str} ({slot_label} run).
Lookback window: {window}.

Search results collected for this window:
{search_block}

Write the email body as clean HTML (no <html>/<body> wrapper tags needed).
Use <h2> for section headers, <p> for text, <a href=\"...\"> for all source links.
Keep total body under 800 words.

Exact structure required:
<h2>\U0001f525 Top 3-5 Stories</h2>
<h2>Anthropic Updates</h2>
<h2>OpenAI Updates</h2>
<h2>Google / Gemini Updates</h2>
<h2>New AI Companies &amp; Launches</h2>
<h2>\U0001f426 X.com Tips &amp; Threads</h2>
<h2>⭐ Read This First</h2>

Rules:
- Every factual claim must link to its source inline.
- If a section has nothing notable in this window, write: No significant updates in this window.
- No \"as an AI\" disclaimers. No closing sign-off. No preamble.
- Output ONLY the HTML body, nothing else."""

    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=MODEL,
        max_tokens=2048,
        messages=[{"role": "user", "content": prompt}],
    )
    return subject, msg.content[0].text.strip()


def send_email(subject: str, html_body: str, gmail_user: str, app_password: str) -> None:
    import re
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = f"{SENDER_NAME} <{gmail_user}>"
    msg["To"]      = RECIPIENT
    plain = re.sub(r"<[^>]+>", "", html_body).strip()
    msg.attach(MIMEText(plain, "plain"))
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, app_password)
        server.sendmail(gmail_user, RECIPIENT, msg.as_string())
    print(f"✓ Email sent  →  {RECIPIENT}")
    print(f"  Subject: {subject}")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Brief runner")
    parser.add_argument("--slot", choices=["midday", "evening"], default=None)
    args = parser.parse_args()

    now = datetime.now(AMMAN_TZ)
    slot, window = detect_slot(args.slot)
    print(f"[AI Brief] slot={slot}  amman_time={now.strftime('%H:%M')}  date={now.strftime('%d %b %Y')}")

    for var in ("ANTHROPIC_API_KEY", "GMAIL_USER", "GMAIL_APP_PASSWORD"):
        if not os.environ.get(var):
            sys.exit(f"[error] Missing required env var: {var}")

    brave_key  = os.environ.get("BRAVE_SEARCH_API_KEY", "")
    gmail_user = os.environ["GMAIL_USER"]
    gmail_pass = os.environ["GMAIL_APP_PASSWORD"]
    month_year = now.strftime("%B %Y")

    if brave_key:
        print(f"Searching the web for {month_year} AI news …")
        search_results = gather_search_results(brave_key, month_year)
    else:
        print("[info] BRAVE_SEARCH_API_KEY not set — Claude will rely on training knowledge")
        search_results = {}

    print("Compiling brief with Claude …")
    subject, html_body = compile_brief(slot, window, now, search_results)

    print("Sending email …")
    send_email(subject, html_body, gmail_user, gmail_pass)


if __name__ == "__main__":
    main()
