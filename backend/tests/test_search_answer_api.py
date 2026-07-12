import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app, get_research_service
from app.schemas import SearchAnswerResponse


class FakeResearchService:
    async def answer(self, request):
        return SearchAnswerResponse(
            run_id="run-1",
            status="completed",
            answer="Answer [S1]",
            sources=[],
            warnings=[],
            elapsed_ms=1,
        )


@pytest.mark.asyncio
async def test_search_answer_api_accepts_explicit_web_opt_in() -> None:
    app.dependency_overrides[get_research_service] = lambda: FakeResearchService()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/search-answer",
                json={"question": "GroundedSeek 如何联网研究？", "use_web": True},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["answer"] == "Answer [S1]"


@pytest.mark.asyncio
async def test_search_answer_api_requires_explicit_web_opt_in() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/search-answer",
            json={"question": "GroundedSeek 如何联网研究？"},
        )

    assert response.status_code == 422
