# Scoring

Scores are always computed in trusted code (`backend/app/services/scoring.py`). A model may suggest factor inputs, labelled `ai_suggested`. It never sets the score.

## Weighted (default)

`score = Σ weight × factor`, each factor 0–100, weights sum to 1.

| Factor | Default weight | How it is derived |
|---|---|---|
| Customer impact | 0.25 | Negative-sentiment share and severity of the cited feedback |
| Business impact | 0.25 | Share of ARR belonging to affected customers, plus funnel drop where measured |
| Strategic alignment | 0.20 | Match against the workspace's strategic priorities |
| Evidence confidence | 0.15 | Computed from the evidence (below). Not editable |
| Reach | 0.10 | Share of customers affected |
| Implementation feasibility | 0.05 | Related engineering items and their state |

Admins can change method and weights in **Settings & Governance → Scoring**. Weights must sum to 1.00, otherwise the API returns 422. Saving re-ranks every opportunity.

A PM can override any factor except evidence confidence on the opportunity page. Overrides are labelled `manual`, noted with the PM's reason and written to the audit log.

## RICE

`Reach × Impact × Confidence / Effort`, with confidence taken from evidence confidence.

## Evidence confidence

A 0–1 measure of data quality. It is not the probability that the idea will work.

| Component | Weight |
|---|---|
| Volume: log-scaled unique customers | 0.30 |
| Independence: unique customers ÷ records | 0.20 |
| Source diversity: feedback, support, data | 0.20 |
| Quantitative corroboration | 0.20 |
| Recency | 0.10 |
| Penalties: contradictions (max 0.25), flagged text (max 0.15), unknown customer identity | subtracted |

Quality labels: high, medium, low. A decision on a low-quality opportunity is recorded, but it does not count toward **evidence-backed decisions** (the north-star measure).

## North star

**Weekly Evidence-Backed Product Decisions (WEBPD):** decisions in the week whose opportunity had verified evidence behind every claim. The supporting measures on Overview come from `GET /metrics/north-star`.
