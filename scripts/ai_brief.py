#!/usr/bin/env python3
"""AI Brief — automated AI industry news digest sent to rami@trilot.com.

Schedule (Asia/Amman, UTC+3):
  Midday  — 13:00  → lookback: last 12 h (since 01:00 Amman time today)
  Evening — 19:00  → lookback: last  6 h (since 13:00 Amman time today)

Required env vars:
  ANTHROPIC_API_KEY   — Anthropic API key
  TAVILY_API_KEY      — Tavily search API key (tavily.com)
  GMAIL_FROM          — sender Gmail address
  GMAIL_APP_PASSWORD  — Gmail App Password (not account password)
  RUN_SLOT            — optional override: "midday" or "evening"
"""

import os
import smtplib
import sys
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
import pytz
from tavily import TavilyClient

AMMAN_TZ = pytz.timezone("Asia/Amman")
RECIPIENT = "rami@trilot.com"
MODEL = "claude-sonnet-4-6"


# ── Slot detection ────────────────────────────────────────────────────────────

def determine_slot() -> tuple[str, str, str]:
    """Return (slot, lookback_description, formatted_date)."""
    override = os.environ.get("RUN_SLOT", "").strip().lower()
    now = datetime.now(AMMAN_TZ)
    date_str = now.strftime("%d %b %Y")
    hour = now.hour

    if override == "midday" or (not override and 12 <= hour < 15):
        return "midday", "last 12 hours (since 01:00 Amman time today)", date_str
    if override == "evening" or (not override and 18 <= hour < 21):
        return "evening", "last 6 hours (since 13:00 Amman time today)", date_str

    # Outside both windows (e.g. manual trigger without override) — default midday
    print(f"[warn] Hour {hour} outside scheduled windows; defaulting to midday.", file=sys.stderr)
    return "midday", "last 12 hours", date_str


# ── Search ────────────────────────────────────────────────────────────────────

SEARCH_QUERIES = [
    "Anthropic Claude news announcements today",
    "OpenAI GPT ChatGPT latest updates today",
    "Google Gemini AI Studio Vertex AI news today",
    "new AI startup company model product launch funding 2026",
    "AI tips prompt engineering Claude ChatGPT workflow X twitter thread 2026",
]


def run_searches(client: TavilyClient) -> str:
    """Run all queries and return a combined text block for the LLM."""
    sections = []
    for query in SEARCH_QUERIES:
        try:
            resp = client.search(
                query=query,
                search_depth="advanced",
                max_results=5,
                include_answer=True,
            )
            lines = [f"=== {query} ===", f"Summary: {resp.get('answer', '(none)')}"]
            for r in resp.get("results", []):
                snippet = r.get("content", "")[:400].replace("\n", " ")
                lines.append(f"- [{r.get('title', '')}]({r.get('url', '')}): {snippet}")
            sections.append("\n".join(lines))
        except Exception as exc:
            print(f"[warn] Search failed for '{query}': {exc}", file=sys.stderr)
    return "\n\n".join(sections)


# ── Email compilation ─────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are an AI industry research editor who compiles concise, factual email briefs.
Write tight, journalist-style prose. No preambles, no sign-offs, no filler.
Every factual claim must include its source as a hyperlink.
If a section has nothing notable, write exactly: No significant updates in this window.
Total body under 800 words. Output clean light HTML (no <html>/<body> wrapper).\
"""


def compile_email(
    client: anthropic.Anthropic,
    slot: str,
    lookback: str,
    date_str: str,
    raw_research: str,
) -> tuple[str, str]:
    """Ask Claude to turn raw search results into the structured brief.

    Returns (subject, html_body).
    """
    slot_label = "Midday" if slot == "midday" else "Evening"
    subject = f"AI Brief — {slot_label} — {date_str}"

    user_message = f"""\
Today: {date_str}. Run: {slot_label}. Lookback window: {lookback}.

RAW RESEARCH:
{raw_research}

Compile the brief with these exact sections, using <h2> headers:
1. 🔥 Top 3–5 Stories — one paragraph each with source link
2. Anthropic Updates
3. OpenAI Updates
4. Google / Gemini Updates
5. New AI Companies & Launches
6. 🐦 X.com Tips & Threads — 3–5 items with links where available
7. ⭐ Read This First — the single most important item in one line (put this LAST in the body)

Rules:
- Every claim links to its source
- Under 800 words total
- No "as an AI" preambles, no closing sign-off
- Output only the inner HTML body content\
"""

    msg = client.messages.create(
        model=MODEL,
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
    )
    return subject, msg.content[0].text


# ── Gmail send ────────────────────────────────────────────────────────────────

def send_email(gmail_from: str, app_password: str, subject: str, html_body: str) -> None:
    plain = (
        "This brief is formatted in HTML. "
        "Please open it in an HTML-compatible email client."
    )
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_from
    msg["To"] = RECIPIENT
    msg.attach(MIMEText(plain, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(gmail_from, app_password)
        smtp.sendmail(gmail_from, RECIPIENT, msg.as_string())

    print(f"Sent: {subject}  →  {RECIPIENT}")


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    slot, lookback, date_str = determine_slot()
    print(f"Slot: {slot} | Date: {date_str} | Lookback: {lookback}")

    tavily = TavilyClient(api_key=os.environ["TAVILY_API_KEY"])
    anthropic_client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    gmail_from = os.environ["GMAIL_FROM"]
    gmail_app_password = os.environ["GMAIL_APP_PASSWORD"]

    print("Searching...")
    raw_research = run_searches(tavily)

    print("Compiling with Claude...")
    subject, html_body = compile_email(
        anthropic_client, slot, lookback, date_str, raw_research
    )

    print("Sending...")
    send_email(gmail_from, gmail_app_password, subject, html_body)


if __name__ == "__main__":
    main()
