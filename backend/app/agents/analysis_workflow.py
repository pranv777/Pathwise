"""A checkpointed preparation workflow, advancing one saved stage per request."""

from __future__ import annotations

from itertools import pairwise
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.analysis_checkpoint import AnalysisSaver
from app.agents.interview_agent import run_interview_generate
from app.agents.job_matching_agent import run_job_matching_agent
from app.agents.learning_agent import run_learning_agent
from app.agents.skill_gap_agent import run_skill_gap_agent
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


def analyze_job(state: AnalysisState) -> dict:
    return {
        "match": run_job_matching_agent(
            StudentProfile.model_validate(state["profile"]),
            JobListing.model_validate(state["job"]),
        ).model_dump()
    }


def identify_gaps(state: AnalysisState) -> dict:
    return {
        "skill_gap": run_skill_gap_agent(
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


def build_analysis_graph(saver: AnalysisSaver):
    builder = StateGraph(AnalysisState)
    for name, node in zip(
        STEPS, (analyze_job, identify_gaps, build_roadmap, prepare_interview)
    ):
        builder.add_node(name, node)
    builder.add_edge(START, STEPS[0])
    for previous, following in pairwise(STEPS):
        builder.add_edge(previous, following)
    builder.add_edge(STEPS[-1], END)
    return builder.compile(checkpointer=saver, interrupt_after=list(STEPS[:-1]))
