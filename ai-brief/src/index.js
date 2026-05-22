// AI Brief — Cloudflare Worker
// Cron triggers: 10:00 UTC (13:00 Amman) and 16:00 UTC (19:00 Amman)
// Asia/Amman = UTC+3 year-round (Jordan abolished DST in 2022)

const AMMAN_OFFSET = 3;
const RECIPIENT = 'rami@trilot.com';

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(runBrief(env, null));
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/run' && request.method === 'POST') {
      const slot = url.searchParams.get('slot') || null; // ?slot=midday or ?slot=evening
      const authHeader = request.headers.get('Authorization') || '';
      if (authHeader !== `Bearer ${env.RUN_SECRET}`) {
        return new Response('Unauthorized', { status: 401 });
      }
      try {
        await runBrief(env, slot);
        return new Response('Brief sent', { status: 200 });
      } catch (err) {
        console.error('[ai-brief] Manual run error:', err);
        return new Response(`Error: ${err.message}`, { status: 500 });
      }
    }
    return new Response('AI Brief Worker — POST /run with Bearer token to trigger manually', { status: 200 });
  },
};

// ── Slot detection ─────────────────────────────────────────────────────────

function detectSlot(forceSlot) {
  if (forceSlot === 'midday' || forceSlot === 'evening') return forceSlot;
  const ammanHour = (new Date().getUTCHours() + AMMAN_OFFSET) % 24;
  if (ammanHour >= 12 && ammanHour < 15) return 'midday';
  if (ammanHour >= 18 && ammanHour < 21) return 'evening';
  // Fallback: if before 14:00 UTC treat as midday cron, else evening
  return new Date().getUTCHours() < 14 ? 'midday' : 'evening';
}

function getAmmanDate() {
  return new Intl.DateTimeFormat('en-GB', {
    day: '2-digit', month: 'short', year: 'numeric',
    timeZone: 'Asia/Amman',
  }).format(new Date());
}

// ── Main orchestrator ──────────────────────────────────────────────────────

async function runBrief(env, forceSlot) {
  const slot = detectSlot(forceSlot);
  const date = getAmmanDate();
  const ammanHour = (new Date().getUTCHours() + AMMAN_OFFSET) % 24;
  const lookback = slot === 'midday'
    ? 'last 12 hours (since 01:00 Amman time today)'
    : 'last 6 hours (since 13:00 Amman time today)';
  const subject = slot === 'midday'
    ? `AI Brief - Midday - ${date}`
    : `AI Brief - Evening - ${date}`;

  console.log(`[ai-brief] Running ${slot} brief for ${date}`);

  const htmlBody = await callClaude(
    env.ANTHROPIC_API_KEY,
    slot, date, ammanHour, lookback, subject,
  );

  const gmailToken = await refreshGmailToken(
    env.GMAIL_CLIENT_ID,
    env.GMAIL_CLIENT_SECRET,
    env.GMAIL_REFRESH_TOKEN,
  );

  await sendGmailEmail(gmailToken, RECIPIENT, subject, htmlBody, env.SENDER_EMAIL);
  console.log(`[ai-brief] ${slot} brief delivered to ${RECIPIENT}`);
}

// ── Claude API (with built-in web search) ─────────────────────────────────

const SYSTEM_PROMPT = `You are an AI industry research agent. Return ONLY a valid JSON object — no markdown fences, no preamble, nothing else.
Format: {"htmlBody": "<html-string>"}

The htmlBody must be a complete, self-contained HTML email body (no <html>/<body> wrapper needed, just the content) with inline styles only. Use clear <h2> headers for each section. Keep total content under 800 words.`;

function buildUserPrompt(slot, date, ammanHour, lookback, subject) {
  return `Today is ${date}. Amman local time: ~${ammanHour}:00. This is the ${slot.toUpperCase()} run.
Lookback window: ${lookback}.

STEP 1 — Web search (aggressively, restrict results to the lookback window):

A) News & updates from:
   - Anthropic: Claude models, Claude Code, Claude.ai, API, pricing, new features
   - OpenAI: GPT models, ChatGPT, Sora, API, agents, any major announcements
   - Google: Gemini models, AI Studio, Vertex AI, image generation tools
   - Any newly launched, newly funded, or newly viral AI company / model / tool

B) X.com (Twitter) intel in the lookback window:
   - Power-user tips, prompt techniques, workflow hacks for Claude / ChatGPT / Gemini
   - Notable posts from @AnthropicAI @OpenAI @GoogleAI @GeminiApp @sama @demishassabis
   - Trending threads on AI image generation, AI video, and AI agent workflows

STEP 2 — Return a JSON object {"htmlBody": "..."} where htmlBody is an HTML email with EXACTLY these <h2> sections:
1. 🔥 Top 3-5 stories — one paragraph each, source link required
2. Anthropic updates
3. OpenAI updates
4. Google / Gemini updates
5. New AI companies & launches
6. 🐦 X.com tips & threads — 3-5 bullet items, direct tweet links where available
7. ⭐ Read this first — single most important item, one sentence

Rules:
- Every factual claim must have an inline <a href="...">source</a> link
- If a section has nothing in the window, write exactly: No significant updates in this window
- Under 800 words total
- No "as an AI…" preambles, no sign-off
- Do not repeat anything from the previous run's window

Subject line for reference: ${subject}`;
}

async function callClaude(apiKey, slot, date, ammanHour, lookback, subject) {
  const userPrompt = buildUserPrompt(slot, date, ammanHour, lookback, subject);
  let messages = [{ role: 'user', content: userPrompt }];

  // Up to 10 rounds to allow Claude's built-in web_search tool to run
  for (let round = 0; round < 10; round++) {
    const resp = await fetch('https://api.anthropic.com/v1/messages', {
      method: 'POST',
      headers: {
        'x-api-key': apiKey,
        'anthropic-version': '2023-06-01',
        'anthropic-beta': 'web-search-2025-03-05',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        model: 'claude-sonnet-4-6',
        max_tokens: 8192,
        system: SYSTEM_PROMPT,
        tools: [{ type: 'web_search_20250305', name: 'web_search' }],
        messages,
      }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      throw new Error(`Claude API ${resp.status}: ${body}`);
    }

    const data = await resp.json();
    messages.push({ role: 'assistant', content: data.content });

    if (data.stop_reason === 'end_turn') {
      const textBlock = data.content.find(b => b.type === 'text');
      if (!textBlock) throw new Error('Claude returned no text block');
      // Strip markdown fences if Claude wrapped it anyway
      const raw = textBlock.text.trim().replace(/^```json\s*/i, '').replace(/```\s*$/, '');
      const parsed = JSON.parse(raw);
      return parsed.htmlBody;
    }

    if (data.stop_reason === 'tool_use') {
      // Pass tool results back for any tool_use blocks (server-side tools return empty results)
      const toolResults = data.content
        .filter(b => b.type === 'tool_use')
        .map(b => ({ type: 'tool_result', tool_use_id: b.id, content: [] }));
      if (toolResults.length > 0) {
        messages.push({ role: 'user', content: toolResults });
      }
    }
  }

  throw new Error('Claude did not return a final result after 10 rounds');
}

// ── Gmail OAuth token refresh ──────────────────────────────────────────────

async function refreshGmailToken(clientId, clientSecret, refreshToken) {
  const resp = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      client_id: clientId,
      client_secret: clientSecret,
      refresh_token: refreshToken,
      grant_type: 'refresh_token',
    }),
  });
  const data = await resp.json();
  if (!data.access_token) {
    throw new Error(`Gmail token refresh failed: ${JSON.stringify(data)}`);
  }
  return data.access_token;
}

// ── Gmail send ─────────────────────────────────────────────────────────────

function buildMimeMessage(to, from, subject, htmlBody) {
  const boundary = `mp_${Date.now().toString(36)}`;
  // Plaintext fallback: strip all HTML tags
  const plainText = htmlBody.replace(/<[^>]+>/g, ' ').replace(/\s{2,}/g, ' ').trim();

  return [
    `From: ${from}`,
    `To: ${to}`,
    `Subject: ${subject}`,
    'MIME-Version: 1.0',
    `Content-Type: multipart/alternative; boundary="${boundary}"`,
    '',
    `--${boundary}`,
    'Content-Type: text/plain; charset=UTF-8',
    'Content-Transfer-Encoding: quoted-printable',
    '',
    plainText,
    '',
    `--${boundary}`,
    'Content-Type: text/html; charset=UTF-8',
    'Content-Transfer-Encoding: quoted-printable',
    '',
    htmlBody,
    '',
    `--${boundary}--`,
  ].join('\r\n');
}

function toBase64Url(str) {
  const bytes = new TextEncoder().encode(str);
  let binary = '';
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

async function sendGmailEmail(token, to, subject, htmlBody, from) {
  const mime = buildMimeMessage(to, from, subject, htmlBody);
  const raw = toBase64Url(mime);

  const resp = await fetch('https://gmail.googleapis.com/gmail/v1/users/me/messages/send', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ raw }),
  });

  if (!resp.ok) {
    const err = await resp.text();
    throw new Error(`Gmail send failed ${resp.status}: ${err}`);
  }
}
