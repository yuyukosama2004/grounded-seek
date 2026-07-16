# GroundedSeek Eval42 validation

This project-local evaluator reuses GroundedSeek's existing asynchronous Run and Research
Artifact v1 API. It does not add a second research queue or modify the research Core.

The PR command is fully offline:

```bash
cd backend
python -m evals.groundedseek --config evals/config/groundedseek.fixture.json
```

The fixture adapter still calls `POST /api/v1/runs`, polls `GET /api/v1/runs/{run_id}`, and
consumes `GET /api/v1/runs/{run_id}/result`. Search hits, HTML responses, and Ollama outputs are
frozen while the real workflow, retrieval, storage, citation construction, and URL safety
boundary execute normally.
`evals/fixtures/manifest.json` locks the fixture SHA-256 and records the source revision and
capture policy. The static pages are short authored summaries linked to official documentation,
not redistributed full pages.

The 15-case candidate set contains:

- 8 static official-document cases;
- 5 insufficient-evidence cases;
- 2 SSRF-blocking cases.

`accepted_domains`, evidence matchers, and expected outcomes remain scoring-only fields and are
never sent to GroundedSeek. The cases retain their original IDs from
`tests/eval/questions.jsonl`, but owner label review is still pending; the fixture is a candidate
Gold Set rather than a claim of independently verified answer quality.

To run against a live local service:

```bash
cd backend
python -m evals.groundedseek --config evals/config/groundedseek.live.json
```

Set `GROUNDED_SEEK_BASE_URL` when the API does not run at `http://127.0.0.1:8000`.
Exit codes are `0` for pass, `2` for a quality gate failure, `3` for incomplete execution, and
`1` for configuration errors.

The scheduled `.github/workflows/eval-nightly.yml` workflow is inert until repository variable
`GROUNDED_SEEK_NIGHTLY_ENABLED=true` is set and secret `GROUNDED_SEEK_BASE_URL` points to a
protected service with real SearXNG, Readers, and Ollama available. PR reports are retained for
14 days; nightly reports are retained for 30 days.
