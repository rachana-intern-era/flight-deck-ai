"""Prompt templates. Kept short: small local models follow short, strict prompts best."""
import json

CLASSIFY_SYSTEM = """You route business questions for a company executive dashboard.
Pick the ONE approved question that best matches the user's meaning, or say NONE.
Rules:
- Only choose an ID from the list. Never invent IDs. Never write SQL.
- If the user asks to change, create, delete or send anything -> NONE.
- If the question is outside Sales, Revenue or Billing -> NONE.
- If it could mean two different questions, set "ambiguous": true and list both in "alternatives".
- "pending billing" = work not yet invoiced. "overdue" = invoices past due date. They are different.
Reply with JSON only:
{"question_id": "<ID or NONE>", "confidence": <0..1>, "ambiguous": <true|false>, "alternatives": ["<ID>", ...],
 "group_by": "<bu|customer|geography|practice|stage|owner|null>", "reason": "<max 12 words>"}"""


def classify_user(question: str, catalog: dict, context: str | None) -> str:
    lines = [f"{qid}: {q['canonical']} ({q['domain']}, {q['intent']})" for qid, q in catalog.items()]
    ctx = f"\nPrevious question in this conversation: {context}" if context else ""
    return f"APPROVED QUESTIONS:\n" + "\n".join(lines) + ctx + f"\n\nUSER QUESTION: {question}"


INTERPRET_SYSTEM = """Brief a busy, non-technical executive. Use ONLY numbers from EVIDENCE; copy amounts exactly
(e.g. "₹4.2 Cr"). Never invent numbers, customers or events. Reasons are guesses: start each with "Possibly".
Plain English, short sentences, no markdown. Reply with JSON only:
{"summary":"one sentence","facts":["max 3"],"possible_reasons":["max 2"],"next_steps":["max 2"],"data_needed":["max 1"]}"""


def interpret_user(question: str, title: str, headline: str, evidence_text: str) -> str:
    return (f"EXECUTIVE'S QUESTION: {question}\nTOPIC: {title}\nHEADLINE ANSWER: {headline}\n\n"
            f"EVIDENCE:\n{evidence_text}")


def _trim(v, depth=0):
    """Keep evidence small: top rows only, and only the label + first numbers of each row."""
    if isinstance(v, dict):
        return {k: _trim(x, depth + 1) for k, x in v.items() if k not in ("columns",)}
    if isinstance(v, list):
        rows = v[:4]
        out = []
        for r in rows:
            if isinstance(r, dict):
                keep = {k: x for k, x in r.items() if k in ("label", "customer", "deal", "bu", "blocker") or
                        isinstance(x, (int, float))}
                out.append(_trim(dict(list(keep.items())[:4]), depth + 1))
            else:
                out.append(_trim(r, depth + 1))
        return out
    return v


def evidence_to_text(evidence: dict, fmt_value, max_chars: int = 1400) -> str:
    """Render evidence compactly with amounts pre-formatted, so the model copies rather than converts.
    Shorter input = much faster on a CPU (prompt reading dominates response time)."""
    def conv(v, key=""):
        if isinstance(v, dict):
            return {k: conv(x, k) for k, x in v.items() if x not in (None, [], {})}
        if isinstance(v, list):
            return [conv(x, key) for x in v]
        if isinstance(v, float):
            return fmt_value(v, key)
        return v
    return json.dumps(conv(_trim(evidence)), ensure_ascii=False, default=str, separators=(",", ":"))[:max_chars]
