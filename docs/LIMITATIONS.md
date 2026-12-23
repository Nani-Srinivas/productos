# Known limitations

Read these before using ProductOS with real data or a real model.

## Verification status

- **Only the mock LLM provider has been run.** The Anthropic and OpenAI code paths are written but have never been exercised against a live API. The benchmark therefore measures pipeline logic, permissions and recovery, not model reasoning quality. Cost per investigation reads $0 for the same reason. Rerun the benchmark with your provider and expect to tune prompts.
- **The Linear, Jira, Intercom and PostHog connectors have not been tested against the live services.** They follow the vendors' documented APIs. The UI says so when you add one. The seed, CSV and webhook paths are tested.
- **pgvector and the Postgres checkpointer were not exercised.** The development database had no pgvector extension, so tests ran with `USE_PGVECTOR=false` and `CHECKPOINTER=memory`. The migration, vector queries and Postgres checkpointer are untested.
- **Docker images were not built.** `docker-compose.yml` passes `docker compose config`, but the sandbox had no Docker daemon.
- **The New chat screen was written without being run.** The replay it reuses was tested in a browser in both themes. The chat screen itself (the floating box, the no-scroll layout, the live stage while a run is in progress) has not been run yet. Check it first after pulling.
- **Formal unit tests do not exist.** You asked to defer tests until the code was complete. What does exist: the in-repo 100-scenario benchmark, and the smoke checks used during the build (not committed). The frontend was exercised end to end in a real browser against a live API. That run is not committed either.

## Product behaviour

- **Sentiment and topic detection are heuristic** (keyword and pattern based). They are deterministic and explainable, but they misread sarcasm, negation in unusual phrasing, and any topic outside the built-in set. Customer data in other domains will need new topic definitions.
- **Injection detection is a hint.** The regex scanner flags about 70% of the benchmark's injection strings. The safety guarantee comes from policy and permissions, not detection.
- **Embeddings default to a hash embedder.** It gives stable, repeatable search but weak semantic similarity. Set `EMBEDDING_PROVIDER=openai` for real embeddings.
- **Experiment statistics are two-proportion tests** for conversion-style metrics. There is no sequential testing, CUPED or multiple-comparison correction.
- **Issue creation is the only external write.** `update_issue` and `close_issue` exist as policy-gated tools but have no UI flow.
- **Webhook ingestion accepts JSON records only,** one per request.

## Platform

- The app is light-theme only, apart from the replay and New chat screens, which also have a dark theme. English only, and not audited against WCAG beyond focus states and semantic markup.
- Single-region, single-database. No sharding, no read replicas.
- Access tokens live in `localStorage` (see SECURITY).
