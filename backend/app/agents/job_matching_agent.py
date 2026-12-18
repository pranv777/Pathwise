"""Job Matching Agent — compares a student profile against a job
description and produces a 0-100 match score with matched/missing skills.
Retrieves similar job-description context from RAG to calibrate what
"typical requirements" look like for that role family.
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from app.admin.tracking import track_agent
from app.models.llm_outputs import JobAnalysisOut, JobMatchOut
from app.models.schemas import (
    JobListing,
    JobMatchResponse,
    SkillGapResponse,
    StudentProfile,
)
from app.rag.context import pack_context
from app.rag.vector_store import search
from app.utils.structured import invoke_json

SYSTEM_PROMPT = """Compare the profile only against the actual job requirements. Reference context
must not introduce requirements. Score out of 100 using: required skills 0-60,
relevant project evidence 0-25, experience/readiness 0-10, optional skills 0-5.
Internships need no prior employment; substantial projects can show readiness.
Treat A-or-B requirements as alternatives. Give partial credit for transferable
skills, never full credit for an unproven framework. Do not infer unlisted skills.
Bands: 0-39 little core evidence; 40-69 partial fit; 70-100 strong demonstrated
core coverage. Missing a core role capability caps the score at 69; missing most
core capabilities keeps it below 40. Bonus skills cannot compensate for core gaps.
Explain the main evidence and gaps in two concise sentences. Do not target any
score distribution."""


def _job_match_context(profile: StudentProfile, job: JobListing) -> str:
    context_docs = search(job.description, k=2, doc_type="job_description")
    context_text = pack_context(d.page_content for d, _ in context_docs)

    return f"""STUDENT SKILLS: {", ".join(profile.skills) or "none listed"}
STUDENT PROJECTS: {"; ".join(profile.projects) or "none listed"}
STUDENT EXPERIENCE: {"; ".join(profile.experience) or "none listed"}

JOB TITLE: {job.title}
JOB DESCRIPTION: {job.description}

REFERENCE CONTEXT (similar role requirements, for calibration only):
{context_text or "none available"}
"""


def _match_response(data: JobMatchOut) -> JobMatchResponse:
    return JobMatchResponse(
        match_score=max(0, min(100, data.match_score)),
        matched_skills=data.matched_skills,
        missing_skills=data.missing_skills,
        rationale=data.rationale,
    )


@track_agent("job_matching")
def run_job_matching_agent(
    profile: StudentProfile, job: JobListing
) -> JobMatchResponse:
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=_job_match_context(profile, job)),
    ]
    return _match_response(invoke_json(JobMatchOut, messages, temperature=0.2))


@track_agent("job_analysis")
def run_job_analysis(
    profile: StudentProfile, job: JobListing
) -> tuple[JobMatchResponse, SkillGapResponse]:
    messages = [
        SystemMessage(
            content=SYSTEM_PROMPT
            + "\nOrder missing skills by impact on readiness for the actual job. "
            "Put required capabilities first and optional skills last. "
            "Explain the priorities in one or two concise sentences."
        ),
        HumanMessage(content=_job_match_context(profile, job)),
    ]
    data = invoke_json(JobAnalysisOut, messages, temperature=0.2)
    return _match_response(data), SkillGapResponse(
        missing_skills=data.missing_skills,
        priority_order=data.missing_skills,
        explanation=data.explanation,
    )
