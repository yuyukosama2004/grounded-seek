from datetime import UTC, datetime

from app.retrieval import (
    authority_score,
    chunk_text,
    cosine_rank,
    freshness_score,
    rank_evidence,
    reciprocal_rank_fusion,
    tokenize,
)
from app.schemas import PageDocument


def make_document(source_id: str, content: str) -> PageDocument:
    return PageDocument(
        document_id=f"{source_id}-document",
        source_id=source_id,
        title=source_id,
        url=f"https://example.com/{source_id}",
        canonical_url=f"https://example.com/{source_id}",
        content=content,
        fetched_at=datetime.now(UTC),
        content_hash=source_id,
    )


def test_tokenize_preserves_english_and_builds_chinese_ngrams() -> None:
    tokens = tokenize("Python 静态网页读取")

    assert "python" in tokens
    assert "网页" in tokens
    assert "读取" in tokens


def test_rank_evidence_prioritizes_matching_chinese_chunk() -> None:
    matching = make_document("matching", "静态网页读取使用 HTTPX 和正文抽取。")
    unrelated = make_document("unrelated", "数据库迁移和缓存清理。")

    evidence = rank_evidence("如何进行静态网页读取？", [unrelated, matching])

    assert evidence[0].source_id == "matching"
    assert evidence[0].evidence_id == "E1"


def test_chunk_text_splits_a_long_paragraph() -> None:
    chunks = chunk_text("a" * 1_700, target_chars=800, overlap_chars=100)

    assert len(chunks) == 3
    assert all(len(chunk) <= 800 for chunk in chunks)


def test_rrf_authority_and_freshness_are_deterministic() -> None:
    fused = reciprocal_rank_fusion([[1, 2], [2, 1]])

    assert fused[1] == fused[2]
    assert authority_score("https://docs.example.com/page") > authority_score("https://blog.example.com/page")
    assert freshness_score(datetime.now(UTC)) > freshness_score(datetime(2020, 1, 1, tzinfo=UTC))
    assert cosine_rank([1.0, 0.0], [[0.0, 1.0], [2.0, 0.0]]) == [1, 0]
