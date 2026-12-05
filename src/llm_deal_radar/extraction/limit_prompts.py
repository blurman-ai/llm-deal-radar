"""Промпт извлечения лимитов. Версия входит в контур переизвлечения."""

LIMIT_PROMPT_VERSION = "v1"


def build_limit_extraction_prompt(url: str, text: str, today: str, subject: str) -> str:
    return f"""You extract REAL USAGE LIMITS of LLM/coding-agent offers from a web page.

Subject of verification: {subject}
Page URL: {url}
Today: {today}

Extract every concrete limit or quota relevant to the subject. For each:
- metric: one of rpm|tpm|rpd|tpd|context|max_output|concurrency|credits|cost_overage
  |quota_reset|session_window|fair_use|registration_requirement|other
- value: number if numeric, else null
- value_text: the exact textual form ("20 requests/day", "unlimited", "card required")
- unit: requests|tokens|seconds|usd|percent|none
- window: minute|hour|day|week|month|5h|none
- scope: account|project|key|org|model|ip|unknown
- plan: the exact plan/tier name this limit applies to, or null
- model_id: exact model id if specified, or null
- limit_kind: declared (stated by provider) | observed (measured/reported by user)
- quote: EXACT verbatim substring of the page proving this limit (required)

Rules:
- Do NOT invent numbers. Only what the page says, verbatim.
- If the page is a user report (forum/reddit/github issue), limit_kind = observed.
- If official documentation/pricing, limit_kind = declared.
- Distinguish technical context size from spending quota — different metrics.
- Absence of evidence is not evidence: if the page says nothing about limits, return an empty list.

Return JSON: {{"limits": [ ... ]}}

PAGE TEXT:
{text}
"""
