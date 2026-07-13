from datetime import UTC, datetime

from app.artifacts import build_citations, truncate_artifact
from app.schemas import ArtifactEvidence, ExecutionSummary, ResearchArtifact


def make_artifact() -> ResearchArtifact:
    return ResearchArtifact(
        run_id="run-1",
        question="Question",
        status="completed",
        answer="Answer [S1]",
        evidence=[
            ArtifactEvidence(
                evidence_id="E1",
                source_id="source-1",
                document_id="document-1",
                quote="abcdefghij",
                chunk_index=0,
                relevance_score=1.0,
            ),
            ArtifactEvidence(
                evidence_id="E2",
                source_id="source-2",
                document_id="document-2",
                quote="second quote",
                chunk_index=0,
                relevance_score=0.9,
            ),
        ],
        execution_summary=ExecutionSummary(
            search_rounds=1,
            query_count=1,
            evidence_count=2,
            source_count=2,
        ),
        created_at=datetime.now(UTC),
        total_evidence_count=2,
    )


def test_build_citations_uses_run_local_labels() -> None:
    citations = build_citations("Answer [S2]", [("source-1", ["E1"]), ("source-2", ["E2"])], [])

    assert citations[0].label == "S2"
    assert citations[0].source_id == "source-2"
    assert citations[0].verification_status == "supported"


def test_truncate_artifact_limits_evidence_and_quotes() -> None:
    artifact = truncate_artifact(
        make_artifact(),
        include_evidence=True,
        max_evidence_items=1,
        max_quote_chars=4,
    )

    assert artifact.truncated
    assert artifact.total_evidence_count == 2
    assert [item.evidence_id for item in artifact.evidence] == ["E1"]
    assert artifact.evidence[0].quote == "abcd"


def test_truncate_artifact_can_omit_evidence() -> None:
    artifact = truncate_artifact(
        make_artifact(),
        include_evidence=False,
        max_evidence_items=12,
        max_quote_chars=1_000,
    )

    assert artifact.truncated
    assert artifact.evidence == []
