"""Skill Gap Agent — takes a student profile and target job, identifies
missing skills, and orders them by priority (what to learn first to
maximize interview readiness). Separate from Job Matching Agent so it can
be called standalone once a job is already selected.
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from app.admin.tracking import track_agent
from app.models.llm_outputs import SkillGapOut
from app.models.schemas import JobListing, SkillGapResponse, StudentProfile
from app.utils.structured import invoke_json

SYSTEM_PROMPT = """Identify skills missing for this actual job, using only the supplied profile.
Order the same missing-skills set by role impact: required capabilities first,
optional skills last. Respect alternative requirements. Explain priorities in
one or two concise sentences; do not invent missing requirements."""


@track_agent("skill_gap")
def run_skill_gap_agent(profile: StudentProfile, job: JobListing) -> SkillGapResponse:
    user_content = f"""STUDENT SKILLS: {", ".join(profile.skills) or "none listed"}
JOB TITLE: {job.title}
JOB DESCRIPTION: {job.description}
"""
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ]
    data = invoke_json(SkillGapOut, messages, temperature=0.2)
    return SkillGapResponse(
        missing_skills=data.missing_skills,
        priority_order=data.priority_order or data.missing_skills,
        explanation=data.explanation,
    )
