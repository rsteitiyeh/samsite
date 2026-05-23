#!/usr/bin/env python3
"""
AI Brief agent
Runs twice daily (midday + evening) via GitHub Actions.
Searches AI news -> compiles via Claude API -> sends email.

Required env vars:
  ANTHROPIC_API_KEY  -- Anthropic API key
  SERPER_API_KEY     -- Serper.dev search API key
  GMAIL_USER         -- sender Gmail address (e.g. you@gmail.com)
  GMAIL_APP_PASSWORD -- Gmail App Password (not your login password)

Optional:
  SLOT_OVERRIDE      -- "midday", "evening", or "auto" (default: auto)
  TO_EMAIL           -- recipient (default: rami@trilot.com)
"""

import json
import os
import smtplib
import sys
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
import pytz
import requests

AMMAN_TZ = pytz.timezone("Asia/Amman")
DEFAULT_TO = "rami@trilot.com"
MODEL = "claude-sonnet-4-6"


def get_slot() -> str:
    override = os.environ.get("SLOT_OVERRIDE", "auto").strip().lower()
    if override in ("midday", "evening"):
        return override
    hour = datetime.now(AMMAN_TZ).hour
    if 12 <= hour < 15:
        return "midday"
    if 18 <= hour < 21:
        return "evening"
    return "midday"


def lookback_description(slot: str) -> str:
    return (
        "the last 12 hours (since 01:00 Amman time today)"
        if slot == "midday"
        else "the last 6 hours (since 13:00 Amman time today)"
    )


def web_search(query: str, api_key: str) -> str:
    resp = requests.post(
        "https://google.serper.dev/search",
        json={"q": query, "num": 10},
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        timeout=20,
    )
    resp.raise_for_status()
    items = resp.json().get("organic", [])[:8]
    return "\n".join(
        f"- {i.get('title', '')}: {i.get('snippet', '')} [{i.get('link', '')}]"
        for i in items
    )


def run_searches(serper_key: str) -> dict:
    month_year = datetime.now(AMMAN_TZ).strftime("%B %Y")
    queries = {
        "anthropic": f"Anthropic Claude news announcements {month_year}",
        "openai": f"OpenAI GPT ChatGPT news announcements {month_year}",
        "google": f"Google Gemini AI Studio Vertex news {month_year}",
        "new_ai": f"new AI company launch funding viral model tool {month_year}",
        "x_tips": f"Claude ChatGPT Gemini tips workflow hacks X Twitter {month_year}",
        "x_threads": f"@AnthropicAI @OpenAI @sama @demishassabis AI announcement {month_year}",
        "ai_media": f"AI image generation video agent trending {month_year}",
    }
    results = {}
    for key, q in queries.items():
        try:
            results[key] = web_search(q, serper_key)
        except Exception as exc:
            results[key] = f"[search error: {exc}]"
    return results


def compile_email(slot: str, lookback: str, search_results: dict) -> tuple[str, str]:
    today_str = datetime.now(AMMAN_TZ).strftime("%-d %b %Y")
    slot_label = "Midday" if slot == "midday" else "Evening"
    subject = f"AI Brief -- {slot_label} -- {today_str}"

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    prompt = f"""You are compiling an AI industry digest email.
Run: {slot_label}. Lookback window: {lookback}.

Search results (raw):
{json.dumps(search_results, indent=2)}

Write the email body as light HTML (no doctype/html/body tags) with EXACTLY these sections in order:
1. Top 3-5 stories -- one short paragraph each with a linked source
2. Anthropic updates -- bullet list
3. OpenAI updates -- bullet list
4. Google / Gemini updates -- bullet list
5. New AI companies & launches -- bullet list
6. X.com tips & threads -- 3-5 items with direct tweet/post links
7. Read this first -- the single most important item, one line

Rules:
- Every claim links to its source URL
- If a section has nothing notable: write exactly "No significant updates in this window"
- Total body under 800 words
- No "As an AI..." preambles, no closing sign-off
- Only include items plausibly within the lookback window: {lookback}

Return ONLY a JSON object with two keys:
  "subject": "{subject}"
  "html_body": "<the HTML string>"

No commentary before or after the JSON."""

    msg = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )

    text = msg.content[0].text.strip()
    start, end = text.find("{"), text.rfind("}") + 1
    if start >= 0 and end > start:
        data = json.loads(text[start:end])
        return data["subject"], data["html_body"]

    return subject, text


def send_email(subject: str, html_body: str, slot: str) -> None:
    gmail_user = os.environ["GMAIL_USER"]
    gmail_pass = os.environ["GMAIL_APP_PASSWORD"]
    to_email = os.environ.get("TO_EMAIL", DEFAULT_TO)
    slot_label = "Midday" if slot == "midday" else "Evening"
    today_str = datetime.now(AMMAN_TZ).strftime("%-d %b %Y")

    full_html = f"""<!DOCTYPE html>
<html>
<body style="font-family:Arial,sans-serif;font-size:14px;line-height:1.6;color:#222;max-width:680px;margin:0 auto;padding:20px;">
<p style="font-size:12px;color:#888;margin-bottom:20px;">{slot_label} run &middot; {today_str} &middot; AI Brief agent</p>
{html_body}
</body>
</html>"""

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = to_email
    msg.attach(MIMEText(full_html, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(gmail_user, gmail_pass)
        smtp.sendmail(gmail_user, [to_email], msg.as_string())

    print(f"[OK] Sent '{subject}' -> {to_email}")


def main() -> None:
    slot = get_slot()
    lookback = lookback_description(slot)
    print(f"AI Brief | slot={slot} | lookback={lookback}")

    serper_key = os.environ.get("SERPER_API_KEY", "")
    if not serper_key:
        sys.exit("ERROR: SERPER_API_KEY is not set")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ERROR: ANTHROPIC_API_KEY is not set")
    if not os.environ.get("GMAIL_USER") or not os.environ.get("GMAIL_APP_PASSWORD"):
        sys.exit("ERROR: GMAIL_USER / GMAIL_APP_PASSWORD are not set")

    print("Searching...")
    results = run_searches(serper_key)

    print("Compiling with Claude...")
    subject, html_body = compile_email(slot, lookback, results)

    print("Sending...")
    send_email(subject, html_body, slot)


if __name__ == "__main__":
    main()
