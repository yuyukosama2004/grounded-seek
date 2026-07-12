import re
from collections.abc import Iterable

from rank_bm25 import BM25Okapi

from app.schemas import Evidence, PageDocument

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_.:-]+|[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for match in TOKEN_PATTERN.findall(text.lower()):
        if match.isascii():
            tokens.append(match)
            continue
        if len(match) == 1:
            tokens.append(match)
            continue
        tokens.extend(match[index : index + 2] for index in range(len(match) - 1))
        tokens.extend(match[index : index + 3] for index in range(len(match) - 2))
    return tokens


def chunk_text(text: str, *, target_chars: int = 800, overlap_chars: int = 120) -> list[str]:
    paragraphs = [paragraph.strip() for paragraph in text.splitlines() if paragraph.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > target_chars:
            if current:
                chunks.append(current)
                current = ""
            for start in range(0, len(paragraph), target_chars - overlap_chars):
                chunks.append(paragraph[start : start + target_chars])
            continue
        candidate = f"{current}\n{paragraph}".strip()
        if current and len(candidate) > target_chars:
            chunks.append(current)
            current = current[-overlap_chars:] + "\n" + paragraph
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def rank_evidence(
    question: str,
    documents: Iterable[PageDocument],
    *,
    max_items: int = 8,
) -> list[Evidence]:
    candidates: list[tuple[PageDocument, int, str]] = []
    for document in documents:
        candidates.extend(
            (document, index, chunk)
            for index, chunk in enumerate(chunk_text(document.content))
            if tokenize(chunk)
        )
    if not candidates:
        return []

    corpus = [tokenize(chunk) for _, _, chunk in candidates]
    query_tokens = tokenize(question)
    bm25_scores = BM25Okapi(corpus).get_scores(query_tokens)
    query_token_set = set(query_tokens)
    scores = [
        float(score) + len(query_token_set.intersection(tokens)) / max(len(query_token_set), 1)
        for score, tokens in zip(bm25_scores, corpus, strict=True)
    ]
    max_score = max(scores) if len(scores) else 0.0
    ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)[:max_items]
    return [
        Evidence(
            evidence_id=f"E{rank + 1}",
            document_id=candidates[index][0].document_id,
            source_id=candidates[index][0].source_id,
            title=candidates[index][0].title,
            url=candidates[index][0].canonical_url,
            quote=candidates[index][2],
            chunk_index=candidates[index][1],
            relevance_score=float(score / max_score) if max_score > 0 else 0.0,
        )
        for rank, (index, score) in enumerate(ranked)
    ]
