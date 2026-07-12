from urllib.parse import urlsplit

from app.readers.github_reader import GithubReader
from app.readers.http_reader import ExtractionError, HttpReader, UnsupportedContentType
from app.readers.pdf_reader import PdfReader
from app.readers.playwright_reader import PlaywrightReader
from app.schemas import PageDocument, SearchHit


class ReaderRouter:
    def __init__(
        self,
        http_reader: HttpReader,
        pdf_reader: PdfReader,
        github_reader: GithubReader,
        playwright_reader: PlaywrightReader | None = None,
    ) -> None:
        self.http_reader = http_reader
        self.pdf_reader = pdf_reader
        self.github_reader = github_reader
        self.playwright_reader = playwright_reader

    async def fetch(self, hit: SearchHit) -> PageDocument:
        if urlsplit(hit.url).hostname in {"github.com", "www.github.com"}:
            return await self.github_reader.fetch(hit)
        try:
            return await self.http_reader.fetch(hit)
        except UnsupportedContentType as exc:
            if "pdf" in exc.content_type:
                return await self.pdf_reader.fetch(hit)
            raise
        except ExtractionError:
            if self.playwright_reader is None:
                raise
            return await self.playwright_reader.fetch(hit)
