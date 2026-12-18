"""A checkpointed preparation workflow, advancing one graph step per request."""

from __future__ import annotations

from itertools import pairwise
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.analysis_checkpoint import AnalysisSaver
from app.agents.interview_agent import run_interview_generate
from app.agents.job_matching_agent import run_job_analysis, run_job_matching_agent
from app.agents.learning_agent import run_learning_agent
from app.agents.skill_gap_agent import run_skill_gap_agent
from app.config import settings
from app.models.schemas import JobListing, StudentProfile

STEPS = ("job_analysis", "skill_gaps", "learning", "interview")
RESULT_KEYS = ("match", "skill_gap", "roadmap", "interview_questions")


class AnalysisState(TypedDict, total=False):
    profile: dict[str, Any]
    job: dict[str, Any]
    match: dict[str, Any]
    skill_gap: dict[str, Any]
    roadmap: dict[str, Any]
    interview_questions: list[dict[str, Any]]
    parallel_followups: bool


def analyze_job(state: AnalysisState) -> dict:
    match, gap = run_job_analysis(
        StudentProfile.model_validate(state["profile"]),
        JobListing.model_validate(state["job"]),
    )
    return {
        "match": match.model_dump(),
        "skill_gap": gap.model_dump(),
        "parallel_followups": settings.analysis_parallel_followups,
    }


def identify_gaps(state: AnalysisState) -> dict:
    return {
        "skill_gap": run_skill_gap_agent(
            StudentProfile.model_validate(state["profile"]),
            JobListing.model_validate(state["job"]),
        ).model_dump()
    }


def match_job(state: AnalysisState) -> dict:
    return {
        "match": run_job_matching_agent(
            StudentProfile.model_validate(state["profile"]),
            JobListing.model_validate(state["job"]),
        ).model_dump()
    }


def build_roadmap(state: AnalysisState) -> dict:
    gap = state["skill_gap"]
    skills = gap["priority_order"] or gap["missing_skills"]
    job = state["job"]
    return {
        "roadmap": run_learning_agent(
            skills,
            context=f"Prepare for {job['title']} at {job['company']}. {job['description']}",
        ).model_dump()
    }


def prepare_interview(state: AnalysisState) -> dict:
    result = run_interview_generate(
        state["job"]["title"], StudentProfile.model_validate(state["profile"]), 5
    )
    return {"interview_questions": [q.model_dump() for q in result.questions]}


def after_job_analysis(
    state: AnalysisState,
) -> list[Literal["learning", "interview"]]:
    return (
        ["learning", "interview"] if state.get("parallel_followups") else ["learning"]
    )


def after_learning(state: AnalysisState) -> Literal["__end__", "interview"]:
    return END if state.get("parallel_followups") else "interview"


def build_analysis_graph(saver: AnalysisSaver, *, combined: bool = True):
    builder = StateGraph(AnalysisState)
    builder.add_node("learning", build_roadmap)
    builder.add_node("interview", prepare_interview)
    if not combined:
        # LangGraph checkpoints refer to the original graph's edge channels.
        builder.add_node("job_analysis", match_job)
        builder.add_node("skill_gaps", identify_gaps)
        for previous, following in pairwise((START, *STEPS, END)):
            builder.add_edge(previous, following)
        return builder.compile(checkpointer=saver, interrupt_after=list(STEPS[:-1]))

    builder.add_node("job_analysis", analyze_job)
    builder.add_edge(START, "job_analysis")
    builder.add_conditional_edges(
        "job_analysis", after_job_analysis, ["learning", "interview"]
    )
    builder.add_conditional_edges("learning", after_learning)
    builder.add_edge("interview", END)
    return builder.compile(
        checkpointer=saver, interrupt_after=["job_analysis", "learning"]
    )
