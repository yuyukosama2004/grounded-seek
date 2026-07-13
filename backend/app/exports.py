"""Render user-facing exports from the public Research Artifact contract."""

import json

from app.schemas import ResearchArtifact


def artifact_json(artifact: ResearchArtifact) -> str:
    return json.dumps(artifact.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


def artifact_markdown(artifact: ResearchArtifact) -> str:
    lines = [
        "# GroundedSeek Research Report",
        "",
        f"**Question:** {artifact.question}",
        f"**Status:** {artifact.status}",
        f"**Run ID:** `{artifact.run_id}`",
        f"**Created:** {artifact.created_at.isoformat()}",
        "",
        "## Answer",
        "",
        artifact.answer or "No completed answer is available.",
        "",
    ]
    if artifact.warnings:
        lines.extend(["## Warnings", "", *(f"- {warning}" for warning in artifact.warnings), ""])
    lines.extend(["## Sources", ""])
    if artifact.sources:
        lines.extend(
            f"- [{source.citation_label}] [{source.title}]({source.url})"
            for source in artifact.sources
        )
    else:
        lines.append("- No sources were retained for this run.")
    lines.extend(["", "## Execution", ""])
    summary = artifact.execution_summary
    lines.extend(
        [
            f"- Search rounds: {summary.search_rounds}",
            f"- Evidence items: {summary.evidence_count}",
            f"- Sources: {summary.source_count}",
        ]
    )
    return "\n".join(lines) + "\n"
