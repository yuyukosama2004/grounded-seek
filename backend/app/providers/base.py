from abc import ABC, abstractmethod

from app.schemas import SearchHit


class SearchProvider(ABC):
    name: str

    @abstractmethod
    async def search(self, query: str, *, max_results: int) -> list[SearchHit]:
        raise NotImplementedError


class MockSearchProvider(SearchProvider):
    """Deterministic provider used by unit tests and local service tests."""

    name = "mock"

    def __init__(self, hits: list[SearchHit]) -> None:
        self.hits = hits
        self.queries: list[str] = []

    async def search(self, query: str, *, max_results: int) -> list[SearchHit]:
        self.queries.append(query)
        return self.hits[:max_results]
