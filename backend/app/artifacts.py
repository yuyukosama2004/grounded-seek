import re

from app.schemas import ArtifactCitation, ArtifactEvidence, ResearchArtifact

_CITATION_PATTERN = re.compile(r"\[S(\d+)\]")


def build_citations(
    answer: str | None,
    source_evidence: list[tuple[str, list[str]]],
    warnings: list[str],
) -> list[ArtifactCitation]:
    labels = {int(match) for match in _CITATION_PATTERN.findall(answer or "")}
    has_unknown = any(
        warning.startswith("Answer cited unknown source IDs:") for warning in warnings
    )
    has_conflict = any(
        warning.startswith("Sources contain potentially conflicting") for warning in warnings
    )
    citations: list[ArtifactCitation] = []
    for index, (source_id, evidence_ids) in enumerate(source_evidence, start=1):
        if index not in labels:
            continue
        status = "unknown" if has_unknown else "conflicting" if has_conflict else "supported"
        citations.append(
            ArtifactCitation(
                label=f"S{index}",
                source_id=source_id,
                evidence_ids=evidence_ids,
                verification_status=status,
            )
        )
    return citations


def truncate_artifact(
    artifact: ResearchArtifact,
    *,
    include_evidence: bool,
    max_evidence_items: int,
    max_quote_chars: int,
) -> ResearchArtifact:
    evidence = artifact.evidence if include_evidence else []
    truncated = not include_evidence and bool(artifact.evidence)
    if len(evidence) > max_evidence_items:
        evidence = evidence[:max_evidence_items]
        truncated = True

    clipped_evidence: list[ArtifactEvidence] = []
    for item in evidence:
        quote = item.quote[:max_quote_chars]
        if quote != item.quote:
            truncated = True
        clipped_evidence.append(item.model_copy(update={"quote": quote}))

    return artifact.model_copy(
        update={
            "evidence": clipped_evidence,
            "truncated": artifact.truncated or truncated,
            "total_evidence_count": artifact.total_evidence_count or len(artifact.evidence),
        }
    )
