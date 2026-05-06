from __future__ import annotations

import json
import os

import anthropic

MODEL = "claude-sonnet-4-6"

_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    return _client


def generate_questions(
    interviewer: dict,
    candidate: dict,
    role: str,
    resume_text: str,
    rubric_text: str,
    question_bank_text: str,
) -> list[dict]:
    """
    Generate 5-7 tailored interview questions for one interviewer.
    Returns list of {question, signal, follow_up}.

    Prompt caching is applied to the static content (rubric + question bank)
    so repeated calls across multiple interviewers on the same run reuse the cache.
    """
    client = _get_client()

    focus = ", ".join(interviewer["focus_areas"])
    system_prompt = (
        "You are an expert technical recruiter helping interviewers run structured, signal-rich interviews. "
        "Output valid JSON only — no prose, no markdown fences. "
        "Return a JSON array of 5 to 7 objects, each with keys: "
        '"question" (string), "signal" (string, what behavior/skill this probes), '
        '"follow_up" (string, one concrete follow-up question).'
    )

    user_content = [
        {
            "type": "text",
            "text": (
                f"Interviewer: {interviewer['name']}\n"
                f"Focus area: {focus}\n"
                f"Role: {role}\n\n"
                f"Candidate resume:\n{resume_text}\n\n"
            ),
        },
        # Static content — cache these so repeated calls across interviewers reuse cache
        {
            "type": "text",
            "text": f"Interview rubric for the {role} role:\n{rubric_text}\n\n",
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": (
                f"Question bank for focus area '{focus}':\n{question_bank_text}\n\n"
                "Generate 5–7 interview questions tailored to this specific candidate and role. "
                "Draw inspiration from the question bank but customize for the candidate's background. "
                "Return JSON only."
            ),
            "cache_control": {"type": "ephemeral"},
        },
    ]

    response = client.messages.create(
        model=MODEL,
        max_tokens=2048,
        system=system_prompt,
        messages=[{"role": "user", "content": user_content}],
    )

    raw = response.content[0].text.strip()
    # Strip accidental markdown fences
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

    questions: list[dict] = json.loads(raw)
    return questions
