#!/usr/bin/env python3
"""AI Brief — scheduled research-and-email agent.

Triggered by GitHub Actions twice daily. Determines its run slot from the
current Asia/Amman time, runs a Claude research session with web search,
and sends the compiled brief to rami@trilot.com via Gmail SMTP.

Required environment variables:
  ANTHROPIC_API_KEY   — Anthropic API key
  GMAIL_SENDER        — Gmail address used as From
  GMAIL_APP_PASSWORD  — Gmail app password for SMTP auth

Optional:
  FORCE_RUN_SLOT      — 'midday' | 'evening'  (overrides auto-detect)
"""

import os
import smtplib
import sys
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic

# ── Constants ────────────────────────────────────────────────────────────────

AMMAN_TZ = timezone(timedelta(hours=3))
RECIPIENT = "rami@trilot.com"

SYSTEM_PROMPT = """You are an AI industry research agent producing a concise daily brief.
Rules:
- Every claim must link to its source as a markdown hyperlink.
- If a section has nothing notable, write exactly: No significant updates in this window.
- Total body must stay under 800 words.
- No "as an AI" preambles, no closing sign-off.
- Do not pad empty sections."""

RESEARCH_PROMPT = """
You are an AI industry research agent. The run slot and lookback window are already determined
for you and provided below — do not re-determine them.

RUN_SLOT: {slot}
LOOKBACK_WINDOW: last {hours} hours (since {since} Amman time)
TODAY_DATE: {today}

STEP 1 — Research (use web search aggressively, restrict to the lookback window above):

A) News and updates from:
   - Anthropic — Claude models, Claude Code, Claude.ai, API, pricing, new features
   - OpenAI — GPT models, ChatGPT, Sora, API, agents
   - Google — Gemini models, AI Studio, Vertex AI, image generation
   - Any newly launched, newly funded, or newly viral AI company, model, tool, or product

B) X.com (Twitter) intel within the lookback window:
   - Power-user tips, prompt techniques, workflow hacks for Claude, ChatGPT, Gemini
   - Notable posts from @AnthropicAI, @OpenAI, @GoogleAI, @GeminiApp, @sama, @demishassabis
   - Trending threads on AI image generation, AI video tools, and AI agent workflows

STEP 2 — Compile a brief with EXACTLY this structure (use these exact section headers):

SUBJECT: AI Brief — {slot_label} — {today}

BODY:
## 🔥 Top 3-5 Stories
[one short paragraph each, with source link]

## Anthropic Updates
[content or: No significant updates in this window.]

## OpenAI Updates
[content or: No significant updates in this window.]

## Google / Gemini Updates
[content or: No significant updates in this window.]

## New AI Companies & Launches
[content or: No significant updates in this window.]

## 🐦 X.com Tips & Threads
[3-5 items with direct tweet links, or: No significant updates in this window.]

## ⭐ Read This First
[single most important item in one line]

Output ONLY the subject line on the first line (starting with "SUBJECT: "),
then a blank line, then "BODY:", then the body. Nothing else before or after.
"""


def detect_slot(force: str = "") -> tuple[str, int, str, str]:
    """Returns (slot, lookback_hours, since_time_str, slot_label)."""
    if force.lower() == "midday":
        return "midday", 12, "01:00", "Midday"
    if force.lower() == "evening":
        return "evening", 6, "13:00", "Evening"

    now = datetime.now(AMMAN_TZ)
    hour = now.hour
    if 12 <= hour < 15:
        return "midday", 12, "01:00", "Midday"
    if 18 <= hour < 21:
        return "evening", 6, "13:00", "Evening"
    # Fallback: outside expected windows, infer from cron schedule
    if hour < 15:
        return "midday", 12, "01:00", "Midday"
    return "evening", 6, "13:00", "Evening"


def run_research(slot: str, hours: int, since: str, today: str, slot_label: str) -> tuple[str, str]:
    """Call Claude with web_search tool; return (subject, body)."""
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    prompt = RESEARCH_PROMPT.format(
        slot=slot,
        hours=hours,
        since=since,
        today=today,
        slot_label=slot_label,
    )

    response = client.messages.create(
        model="claude-opus-4-8",
        max_tokens=4096,
        system=SYSTEM_PROMPT,
        tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 12}],
        messages=[{"role": "user", "content": prompt}],
    )

    # Extract the final text block
    full_text = ""
    for block in response.content:
        if hasattr(block, "text"):
            full_text += block.text

    # Parse subject and body
    lines = full_text.strip().splitlines()
    subject = ""
    body_lines = []
    in_body = False
    for line in lines:
        if line.startswith("SUBJECT:") and not subject:
            subject = line[len("SUBJECT:"):].strip()
        elif line.strip() == "BODY:":
            in_body = True
        elif in_body:
            body_lines.append(line)

    if not subject:
        subject = f"AI Brief — {slot_label} — {today}"
    body = "\n".join(body_lines).strip()
    return subject, body


def send_email(subject: str, body: str) -> None:
    """Send via Gmail SMTP with an app password."""
    sender = os.environ["GMAIL_SENDER"]
    password = os.environ["GMAIL_APP_PASSWORD"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = RECIPIENT

    # Plain-text version
    msg.attach(MIMEText(body, "plain"))

    # Light HTML version (convert ## headers and line breaks)
    html_body = body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for level, tag in [("## ", "h3"), ("# ", "h2")]:
        lines = html_body.splitlines()
        html_lines = []
        for ln in lines:
            if ln.startswith(level):
                html_lines.append(f"<{tag}>{ln[len(level):]}</{tag}>")
            else:
                html_lines.append(ln)
        html_body = "\n".join(html_lines)
    html_body = html_body.replace("\n\n", "</p><p>").replace("\n", "<br>")
    html_body = f"<html><body><p>{html_body}</p></body></html>"
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender, password)
        server.sendmail(sender, [RECIPIENT], msg.as_string())

    print(f"Email sent to {RECIPIENT}: {subject}")


def main() -> None:
    force = os.environ.get("FORCE_RUN_SLOT", "").strip()
    slot, hours, since, slot_label = detect_slot(force)

    now_amman = datetime.now(AMMAN_TZ)
    today = now_amman.strftime("%d %b %Y")  # e.g. "31 May 2026"

    print(f"Run slot: {slot_label} | Lookback: {hours}h since {since} | Date: {today}")

    subject, body = run_research(slot, hours, since, today, slot_label)
    print(f"Subject: {subject}")
    print("--- Body preview (first 300 chars) ---")
    print(body[:300])
    print("---")

    send_email(subject, body)


if __name__ == "__main__":
    main()
