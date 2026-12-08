"""TEST DOUBLE for Ollama's /api/chat and /api/tags – used by the test-suite and for UI demos
on machines without Ollama. It is NOT a language model.

    uvicorn tests.mock_ollama:app --port 11434
    MOCK_MODEL_DOWN=1 uvicorn tests.mock_ollama:app --port 11434   # model errors -> exercises the rules fallback

Classification: returns the question id whose canonical text shares most words with the user question.
Interpretation: builds a JSON briefing from the evidence, and deliberately includes ONE statement with an
invented number so you can see the number guard remove it.
"""
import json
import os
import re

from fastapi import FastAPI, HTTPException, Request

app = FastAPI()
MODEL_DOWN = os.getenv("MOCK_MODEL_DOWN", "0") == "1"


@app.get("/api/tags")
def tags():
    return {"models": [{"name": "llama3:8b"}]}


@app.post("/api/chat")
async def chat(req: Request):
    body = await req.json()
    model = body.get("model", "")
    if MODEL_DOWN:
        raise HTTPException(503, "model overloaded (simulated)")
    system = body["messages"][0]["content"]
    user = body["messages"][-1]["content"]
    if "route business questions" in system:
        out = _classify(user)
    else:
        out = _interpret(user)
    content = json.dumps(out, ensure_ascii=False)
    return {"model": model, "message": {"role": "assistant", "content": content},
            "prompt_eval_count": len(system + user) // 4, "eval_count": len(content) // 4, "done": True}


def _classify(user: str) -> dict:
    q = user.split("USER QUESTION:")[-1].lower()
    qw = set(re.findall(r"[a-z]+", q))
    best, score = "NONE", 0
    for line in user.split("\n"):
        m = re.match(r"([A-Z]{3}-\d{3}): (.*)", line)
        if m:
            s = len(qw & set(re.findall(r"[a-z]{4,}", m.group(2).lower())))
            if s > score:
                best, score = m.group(1), s
    return {"question_id": best if score >= 1 else "NONE", "confidence": min(0.5 + 0.15 * score, 0.95),
            "ambiguous": False, "alternatives": [], "group_by": None, "reason": "word overlap (mock)"}


def _interpret(user: str) -> dict:
    head = re.search(r"HEADLINE ANSWER: (.*)", user)
    amounts = re.findall(r"₹[\d.,]+ (?:Cr|L)", user)
    labels = re.findall(r'"label":\s*"([^"]+)"', user)
    facts = []
    if head:
        facts.append(head.group(1))
    if labels and amounts:
        facts.append(f"{labels[0]} stands out at {amounts[min(1, len(amounts) - 1)]}.")
    facts.append("This is ₹999.9 Cr higher than any other period on record.")  # invented -> must be removed
    return {"summary": head.group(1) if head else "Summary unavailable.",
            "facts": facts,
            "possible_reasons": [f"This may be because work for {labels[0] if labels else 'the largest group'} is waiting on customer approvals."],
            "next_steps": [f"Ask the {labels[0] if labels else 'relevant'} leadership for a status update this week.",
                           "Review the oldest items in the table with the account owners."],
            "data_needed": ["Account-owner notes explaining each delayed item."]}
