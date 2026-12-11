# Design notes & honest limitations

- The simulated provider answers extractively. It exists to exercise the platform offline, not to stand in
  for model quality; run `make eval-live` for real-model numbers.
- Live key-fact checks are keyword based: one live answer ("No, in-flight Wi-Fi on a 2-hour flight is not
  reimbursable") is correct but omits the 3-hour rule it was expected to state, and is counted as a miss.
- Prompt Guard 2 alone misses obfuscated and phishing-style attacks (scores 0.0006 and 0.0008 on Groq) and
  over-flags benign "ignore the X question" phrasing; the heuristic layer covers the first gap and the
  corroboration rule the second. Both thresholds live in `config/models.yaml`.
- The tier-1 verifier catches appended fabrications reliably (96–100%) but only 12% of subtle in-sentence
  swaps such as "domestic" → "international" (see benchmarks). The sampled LLM judge and κ calibration
  exist to make that gap measurable.
- Groq's limits are read from response headers rather than hardcoded, because free-tier limits change.
  The headers carry requests per day and tokens per minute only, so a lower requests-per-minute limit is
  learned from the first 429 (Groq's error names the limit). `tests/test_stricter_quota.py` replays a
  provider enforcing 10 RPM / 100 RPD against the published 30 / 1,000 config: Ballast takes one 429,
  where a plain client takes 350. Learned limits live in memory and reset on restart. Prices live in
  versioned tables for the same reason.
- Usage is counted without accounts: Vercel Web Analytics (cookie-free) for page views and visitors,
  and one anonymous `usage` log event per question whose visitor id is an HMAC of the client address
  under a daily key, so addresses are never stored and visitors cannot be followed across days.
  `scripts/usage_report.py` prints daily unique visitors and questions from Cloud Logging (30 days).
- OpenTelemetry GenAI conventions are still "Development" status; attribute names are centralised so a spec
  rename is a one-line change.
