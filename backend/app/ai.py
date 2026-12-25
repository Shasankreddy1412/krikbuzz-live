"""Grounded AI helpers. Commentary is always derived from the supplied delivery only."""
import os, httpx

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")

async def llm(prompt: str, max_tokens: int = 100) -> str | None:
    if not GROQ_API_KEY: return None
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {GROQ_API_KEY}"}, json={"model": GROQ_MODEL, "messages":[{"role":"user","content":prompt}],"temperature":0.3,"max_tokens":max_tokens})
            r.raise_for_status(); return r.json()["choices"][0]["message"]["content"].strip()
    except Exception: return None

async def ball_commentary(ball: dict) -> str:
    prompt = ("Write one short cricket commentary line using ONLY these delivery facts. "
              "Do not infer match context, score, player form or events not listed. "
              f"Facts: batter={ball['batter']}; bowler={ball['bowler']}; bat_runs={ball['runs']}; "
              f"extras={ball['extras']}; wicket={ball['wicket']}; legal={ball['legal']}; extra_type={ball.get('extra_type')}. "
              "If uncertain, describe only the outcome.")
    answer = await llm(prompt, 55)
    if answer: return answer
    if ball["wicket"]: return f"WICKET! {ball['batter']} is dismissed."
    if not ball["legal"]: return f"Extra delivery: {ball['extras']} run(s) added."
    total = ball["runs"] + ball["extras"]
    return f"{ball['batter']} takes {total} run(s) off {ball['bowler']}." if total else f"Dot ball! {ball['bowler']} keeps {ball['batter']} quiet."

async def moderate_chat(text: str) -> bool:
    """Return True when allowed. Local guard catches obvious abuse if no LLM is configured."""
    prompt = ("Classify this chat message for targeted harassment, hate, threats, sexual abuse, or severe profanity. "
              "Reply only ALLOW or BLOCK. BLOCK only clearly abusive content. Message: " + text)
    answer = await llm(prompt, 4)
    if answer: return answer.upper().startswith("ALLOW")
    blocked = ["kill yourself", "racial slur", "go die", "rape you", "bomb threat"]
    low = text.lower()
    return not any(term in low for term in blocked)
