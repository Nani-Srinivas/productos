"""Small deterministic text analytics: topics, sentiment, severity and fingerprints.
LLMs may refine labels later, but ingestion and counting never depend on a model."""
from __future__ import annotations

import re

from ..utils import sha256_hex

STOPWORDS = set(
    "a an the and or but if of to in on at for with without from by is are was were be been being it its this that "
    "these those i we you they he she them our your their my me us as so do does did not no can could would should "
    "have has had will just very really also than then there here about into over under up down out more most some any "
    "when what which who how why too much many get got".split()
)

TOPIC_KEYWORDS: dict[str, list[str]] = {
    "workspace_setup": [
        "setup", "set up", "configure", "configuration", "configuring", "wizard", "onboarding", "getting started",
        "workspace config", "complete workspace", "finish setup", "initial setup", "setup instructions",
    ],
    "integrations": ["integration", "integrations", "connect", "connector", "api key", "webhook", "oauth", "sync"],
    "dashboard": ["dashboard", "dashboards", "widget", "widgets", "layout", "redesign", "home screen", "charts"],
    "performance": ["slow", "latency", "loading", "timeout", "timeouts", "lag", "laggy", "performance"],
    "pricing_billing": ["pricing", "price", "billing", "invoice", "charged", "subscription", "refund", "cost"],
    "authentication": ["login", "log in", "sign in", "password", "sso", "2fa", "two-factor", "locked out"],
    "reporting_export": ["export", "report", "reports", "csv", "download", "scheduled report"],
    "notifications": ["notification", "notifications", "email alert", "alerts", "digest"],
    "permissions": ["permission", "permissions", "roles", "access control", "rbac"],
    "mobile": ["mobile", "ios", "android", "phone app"],
}
_TOPIC_RE = {t: [re.compile(r"\b" + re.escape(k) + r"\b", re.I) for k in kws] for t, kws in TOPIC_KEYWORDS.items()}

NEG = set(
    "cannot can't cant unable confusing confused frustrating frustrated broken error errors fail failed failing fails "
    "slow hate annoying stuck blocked bug bugs crash crashes impossible difficult hard unclear painful terrible awful "
    "disappointed disappointing cancel cancelling churn switch switching lost waste useless unusable missing "
    "overwhelming complicated complex tedious clunky outdated ugly cluttered".split()
)
POS = set(
    "love loved great excellent easy helpful intuitive fast perfect awesome happy like enjoy clean simple smooth "
    "prefer wonderful amazing good nice pleased impressed loves likes liked".split()
)
SEVERE = ["cannot", "can't", "unable", "blocked", "unusable", "churn", "cancel", "losing", "impossible", "stuck"]
_NEGATORS = {"not", "no", "never", "nothing", "without", "hardly", "isn't", "wasn't", "don't", "doesn't", "didn't", "aren't"}
_WORD = re.compile(r"[a-z][a-z0-9'_-]+")


def tokens(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


def content_tokens(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in STOPWORDS and len(t) > 2]


def topics_for(text: str) -> list[str]:
    scored: list[tuple[int, str]] = []
    for topic, pats in _TOPIC_RE.items():
        hits = sum(1 for p in pats if p.search(text or ""))
        if hits:
            scored.append((hits, topic))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [t for _, t in scored]


# "I would love an Android app" uses a positive word to make a *request*; it is not praise for something that already exists.
_REQUEST = re.compile(r"\b(would (love|like|prefer|be nice|be great)|(i|we)'d (love|like|prefer)|i wish|we wish|wish (you|there|it)|any chance)\b", re.I)


def sentiment_for(text: str) -> str:
    toks = tokens(text)
    score = 0
    for i, t in enumerate(toks):
        prev = toks[i - 1] if i else ""
        flip = prev in _NEGATORS
        if t in POS:
            score += -1 if flip else 1
        elif t in NEG:
            score += 1 if flip else -1
    if "can't" in toks or "cannot" in toks:
        score -= 1
    if score >= 1 and _REQUEST.search(text or ""):
        return "neutral"
    return "positive" if score >= 1 else "negative" if score <= -1 else "neutral"


def severity_for(text: str) -> float:
    """0..1 – how blocking the complaint sounds."""
    t = (text or "").lower()
    hits = sum(1 for s in SEVERE if s in t)
    return min(1.0, 0.25 * hits + (0.2 if sentiment_for(text) == "negative" else 0.0))


def fingerprint(text: str) -> str:
    toks = sorted(set(content_tokens(text)))[:60]
    return sha256_hex(" ".join(toks))[:32]


def jaccard(a: str, b: str) -> float:
    sa, sb = set(content_tokens(a)), set(content_tokens(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def query_terms(question: str, limit: int = 8) -> list[str]:
    seen: list[str] = []
    for t in content_tokens(question):
        if t not in seen:
            seen.append(t)
    return seen[:limit]
