from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from test_artifact_api import make_repository

from app.main import app, get_run_manager
from app.schemas import ProjectCreateRequest


@pytest.mark.asyncio
async def test_projects_group_runs_and_are_available_through_the_api(tmp_path) -> None:
    repository = await make_repository(tmp_path)
    project = await repository.create_project(ProjectCreateRequest(title="Release research"))
    await repository.create_run("run-2", "Second question", project.project_id)
    manager = SimpleNamespace(repository=repository)
    app.dependency_overrides[get_run_manager] = lambda: manager
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            listed = await client.get("/api/v1/projects")
            history = await client.get(f"/api/v1/projects/{project.project_id}/runs")
            all_runs = await client.get("/api/v1/runs")
    finally:
        app.dependency_overrides.clear()

    assert listed.status_code == 200
    assert listed.json()[0]["run_count"] == 1
    assert history.json() == [
        {
            "run_id": "run-2",
            "project_id": project.project_id,
            "question": "Second question",
            "status": "running",
            "created_at": history.json()[0]["created_at"],
            "completed_at": None,
        }
    ]
    assert {run["run_id"] for run in all_runs.json()} == {"run-1", "run-2"}


@pytest.mark.asyncio
async def test_export_uses_the_research_artifact_contract(tmp_path) -> None:
    repository = await make_repository(tmp_path)
    app.dependency_overrides[get_run_manager] = lambda: SimpleNamespace(repository=repository)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            json_export = await client.get("/api/v1/runs/run-1/export?format=json")
            markdown_export = await client.get("/api/v1/runs/run-1/export?format=markdown")
    finally:
        app.dependency_overrides.clear()

    assert json_export.status_code == 200
    assert json_export.headers["content-type"].startswith("application/json")
    assert json_export.json()["schema_version"] == 1
    assert markdown_export.headers["content-type"].startswith("text/markdown")
    assert "# GroundedSeek Research Report" in markdown_export.text
    assert "[S1] [Source title](https://example.com/source)" in markdown_export.text
