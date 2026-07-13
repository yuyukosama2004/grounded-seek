from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app, get_run_manager
from app.schemas import Evidence, PageDocument
from app.storage import SqliteRepository


async def make_repository(tmp_path) -> SqliteRepository:
    repository = SqliteRepository(tmp_path / "runs.db")
    await repository.initialize()
    await repository.create_run("run-1", "What does the source support?")
    document = PageDocument(
        document_id="document-1",
        source_id="source-1",
        title="Source title",
        url="https://example.com/source",
        canonical_url="https://example.com/source",
        content="The source supports the claim.",
        fetched_at=datetime.now(UTC),
        content_hash="hash",
    )
    await repository.save_document(document)
    await repository.save_evidence(
        "run-1",
        [
            Evidence(
                evidence_id="E1",
                document_id=document.document_id,
                source_id=document.source_id,
                title=document.title,
                url=document.url,
                quote="The source supports the claim.",
                chunk_index=0,
                relevance_score=1.0,
            )
        ],
    )
    await repository.complete_run("run-1", "The source supports the claim. [S1]", [])
    return repository


@pytest.mark.asyncio
async def test_run_result_returns_the_versioned_research_artifact(tmp_path) -> None:
    repository = await make_repository(tmp_path)
    app.dependency_overrides[get_run_manager] = lambda: SimpleNamespace(repository=repository)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/runs/run-1/result")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == 1
    assert payload["citations"][0]["label"] == "S1"
    assert payload["evidence"][0]["content_hash"] == "hash"
    assert payload["execution_summary"]["evidence_count"] == 1


@pytest.mark.asyncio
async def test_run_result_enforces_evidence_output_limits(tmp_path) -> None:
    repository = await make_repository(tmp_path)
    app.dependency_overrides[get_run_manager] = lambda: SimpleNamespace(repository=repository)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/v1/runs/run-1/result?include_evidence=false&max_evidence_items=0"
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["truncated"] is True
    assert response.json()["evidence"] == []


@pytest.mark.asyncio
async def test_result_errors_and_capabilities_use_the_public_schema(tmp_path) -> None:
    repository = await make_repository(tmp_path)
    app.dependency_overrides[get_run_manager] = lambda: SimpleNamespace(repository=repository)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            missing = await client.get("/api/v1/runs/missing/result")
            capabilities = await client.get("/api/v1/capabilities")
    finally:
        app.dependency_overrides.clear()

    assert missing.status_code == 404
    assert missing.json()["error"] == {
        "code": "RUN_NOT_FOUND",
        "message": "The research run does not exist.",
        "retryable": False,
    }
    assert capabilities.status_code == 200
    assert capabilities.json()["research_modes"] == ["standard"]
    assert "ollama_base_url" not in capabilities.json()
