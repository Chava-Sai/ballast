# ADR 0005: Provenance-aware, quality-gated, verify-before-serve answer cache

- Status: accepted
- Date: 2026-12-10

## Context
Semantic caches save quota but fail in three classic ways: they serve stale answers after documents change
(TTL is either too long or wastes the cache), they replay hallucinations at cache speed, and near-duplicate
questions ("domestic" vs "international" meal limit) get each other's answers.

## Decision
1. **Provenance.** Chunk ids are `uuid5(doc, content_hash, occurrence)`, so unchanged chunks keep their
   ids across re-uploads. Each cache entry stores the chunk ids it was grounded on (`deps`). On ingest,
   only removed/changed chunk ids are invalidated (`MatchAny` delete on `deps`).
2. **Quality gate.** Only answers with tier-1 groundedness ≥ 0.8 (and not abstentions) are admitted.
3. **Verify before serve.** A semantic candidate (cosine ≥ 0.92, same prompt version) is served only if the
   new question's retrieval overlaps the cached evidence *and* the new question has no content terms
   missing from both the cached question and answer.
4. Entries are keyed by prompt version so canary measurements are not polluted by cached stable answers.

## Consequences
- A one-section document edit invalidates a small fraction of the cache instead of all of it.
- Semantic hits cost one local retrieval (~tens of ms) for verification: cheap relative to an LLM call.
