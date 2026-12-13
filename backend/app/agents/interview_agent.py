"""Interview Agent — generates role-specific interview questions (grounded
in retrieved interview-prep material) and evaluates candidate answers.
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from app.admin.tracking import track_agent
from app.models.llm_outputs import EvaluationOut, InterviewSetOut
from app.models.schemas import (
    InterviewEvaluateResponse,
    InterviewGenerateResponse,
    InterviewQuestion,
    StudentProfile,
)
from app.rag.context import pack_context
from app.rag.vector_store import search
from app.utils.structured import invoke_json

GENERATE_SYSTEM_PROMPT = """Generate the requested number of role-specific interview questions with useful
model answers. Use mostly technical questions plus a few behavioral questions.
Ground technical content in references and the candidate's demonstrated skills
and projects. Use only categories technical, behavioral, or system_design.
Keep each answer to 2-3 concise sentences (at most 70 words), preserving the key
technical explanation. Behavioral answers should concisely follow STAR. Use
markdown sparingly. Do not invent candidate experience."""

EVALUATE_SYSTEM_PROMPT = """You are an Interview Agent evaluating a candidate's spoken/written
answer to an interview question. Respond with ONLY valid JSON (no markdown fences):

{
  "score": <integer 0-10>,
  "feedback": "2-4 sentences: what was strong, what was missing",
  "improved_answer_tips": ["concrete tip 1", "concrete tip 2"]
}

Be constructive but honest — do not inflate scores for vague or incomplete answers.
"""


@track_agent("interview")
def run_interview_generate(
    role: str, profile: StudentProfile | None, num_questions: int = 5
) -> InterviewGenerateResponse:
    docs = search(f"{role} interview questions", k=3, doc_type="interview_prep")
    retrieved_text = pack_context(d.page_content for d, _ in docs)

    profile_line = (
        f"CANDIDATE SKILLS: {', '.join(profile.skills)}\nCANDIDATE PROJECTS: {'; '.join(profile.projects)}"
        if profile
        else "CANDIDATE PROFILE: not provided"
    )
    user_content = f"""ROLE: {role}
NUMBER OF QUESTIONS: {num_questions}
{profile_line}

RETRIEVED INTERVIEW PREP MATERIAL:
{retrieved_text or "none available"}
"""
    messages = [
        SystemMessage(content=GENERATE_SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ]
    data = invoke_json(InterviewSetOut, messages, temperature=0.5)
    questions = [
        InterviewQuestion(
            question=q.question,
            category=q.category
            if q.category in {"technical", "behavioral", "system_design"}
            else "technical",
            answer=q.answer,
        )
        for q in data.questions
    ]
    return InterviewGenerateResponse(
        questions=questions[:num_questions] if num_questions else questions
    )


@track_agent("interview")
def run_interview_evaluate(
    question: str, answer: str, role: str = ""
) -> InterviewEvaluateResponse:
    user_content = f"""ROLE: {role or "not specified"}
QUESTION: {question}
CANDIDATE ANSWER: {answer}
"""
    messages = [
        SystemMessage(content=EVALUATE_SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ]
    data = invoke_json(EvaluationOut, messages, temperature=0.2)
    return InterviewEvaluateResponse(
        score=max(0, min(10, data.score)),
        feedback=data.feedback,
        improved_answer_tips=data.improved_answer_tips,
    )
