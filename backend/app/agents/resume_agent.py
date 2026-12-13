"""Extract a validated StudentProfile using the configured model provider."""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from app.admin.tracking import track_agent
from app.models.llm_outputs import ResumeOut
from app.models.schemas import Education, StudentProfile
from app.utils.structured import invoke_json

SYSTEM_PROMPT = """Extract the student's resume into the response schema. Normalize and deduplicate
technical skill names (React, PostgreSQL, Docker). Include skills evidenced in
projects or experience. Never invent facts. Use empty strings/lists for unknown
fields. Education years must be strings. Keep project and experience entries to
one concise line each."""


@track_agent("resume")
def run_resume_agent(resume_text: str) -> StudentProfile:
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"RESUME TEXT:\n\n{resume_text[:6000]}"),
    ]
    data = invoke_json(ResumeOut, messages, temperature=0.1)
    return StudentProfile(
        name=data.name,
        email=data.email,
        skills=data.skills,
        education=[Education(**e.model_dump()) for e in data.education],
        projects=data.projects,
        experience=data.experience,
        certifications=data.certifications,
    )
