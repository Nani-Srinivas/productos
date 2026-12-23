"""Source connectors. Each connector yields normalised dict records and a cursor for incremental sync.

`seed`, `csv`, `webhook` and `internal` are fully local. `intercom`, `posthog`, `linear`, `jira` are thin
HTTP adapters written against each vendor's public REST/GraphQL API; they need real credentials and have NOT
been exercised against live accounts in this repo, so treat them as integration points to verify."""
from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)


@dataclass
class FetchResult:
    records: list[dict]
    cursor: str | None = None
    target: str = "signals"  # signals | events | eng


def parse_csv(content: bytes) -> list[dict]:
    """CSV columns: id, content, timestamp [, customer_id, customer_name, segment, plan, arr, product_area, url]"""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    out = []
    for row in reader:
        row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        out.append({
            "source_record_id": row.get("id") or row.get("source_record_id") or "",
            "content": row.get("content") or row.get("text") or row.get("body") or "",
            "timestamp": row.get("timestamp") or row.get("created_at") or "",
            "source_uri": row.get("url") or row.get("source_uri") or None,
            "customer_id": row.get("customer_id") or None,
            "customer_name": row.get("customer_name") or None,
            "segment": row.get("segment") or None,
            "plan": row.get("plan") or None,
            "arr": float(row["arr"]) if row.get("arr") else None,
            "product_area": row.get("product_area") or None,
        })
    return out


async def _get(client: httpx.AsyncClient, url: str, **kw) -> httpx.Response:
    r = await client.get(url, **kw)
    if r.status_code == 429:
        raise RuntimeError(f"rate limited by source (retry-after={r.headers.get('retry-after')})")
    r.raise_for_status()
    return r


async def fetch_intercom(config: dict, creds: dict, cursor: str | None) -> FetchResult:
    token = creds.get("access_token")
    if not token:
        raise ValueError("intercom: access_token missing")
    since = int(cursor) if cursor else 0
    out: list[dict] = []
    async with httpx.AsyncClient(timeout=30, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}) as c:
        body = {"query": {"operator": "AND", "value": [{"field": "updated_at", "operator": ">", "value": since}]}, "pagination": {"per_page": 50}}
        r = await c.post("https://api.intercom.io/conversations/search", json=body)
        r.raise_for_status()
        newest = since
        for conv in r.json().get("conversations", []):
            src = conv.get("source", {})
            text = (src.get("body") or "")
            import re
            text = re.sub(r"<[^>]+>", " ", text).strip()
            if not text:
                continue
            newest = max(newest, int(conv.get("updated_at", 0)))
            contact = (conv.get("contacts", {}).get("contacts") or [{}])[0]
            out.append({"source_record_id": str(conv["id"]), "content": text, "timestamp": conv.get("created_at"),
                        "source_uri": f"https://app.intercom.com/a/inbox/conversation/{conv['id']}",
                        "customer_id": contact.get("id"), "customer_name": src.get("author", {}).get("name")})
    return FetchResult(out, str(newest) if newest else cursor)


async def fetch_linear(config: dict, creds: dict, cursor: str | None) -> FetchResult:
    key = creds.get("api_key")
    if not key:
        raise ValueError("linear: api_key missing")
    q = """query($after: DateTimeOrDuration) { issues(first: 100, filter: {updatedAt: {gt: $after}}) { nodes { identifier title description url createdAt updatedAt state { name } labels { nodes { name } } } } }"""
    async with httpx.AsyncClient(timeout=30, headers={"Authorization": key}) as c:
        r = await c.post("https://api.linear.app/graphql", json={"query": q, "variables": {"after": cursor or "1970-01-01T00:00:00Z"}})
        r.raise_for_status()
        nodes = r.json().get("data", {}).get("issues", {}).get("nodes", [])
    recs = [{"kind": "issue", "provider": "linear", "external_id": n["identifier"], "title": n["title"], "body": n.get("description") or "",
             "status": (n.get("state") or {}).get("name", "open").lower().replace(" ", "_"), "labels": [l["name"] for l in n["labels"]["nodes"]],
             "url": n["url"], "created_at": n["createdAt"], "updated_at": n["updatedAt"]} for n in nodes]
    newest = max((n["updatedAt"] for n in nodes), default=cursor)
    return FetchResult(recs, newest, "eng")


async def fetch_jira(config: dict, creds: dict, cursor: str | None) -> FetchResult:
    base, email, token = config.get("base_url"), creds.get("email"), creds.get("api_token")
    if not (base and email and token):
        raise ValueError("jira: base_url, email and api_token required")
    jql = config.get("jql", "order by updated asc") if not cursor else f'updated > "{cursor}" order by updated asc'
    async with httpx.AsyncClient(timeout=30, auth=(email, token)) as c:
        r = await _get(c, f"{base.rstrip('/')}/rest/api/3/search", params={"jql": jql, "maxResults": 100, "fields": "summary,description,status,labels,created,updated"})
    issues = r.json().get("issues", [])
    recs = [{"kind": "issue", "provider": "jira", "external_id": i["key"], "title": i["fields"]["summary"], "body": str(i["fields"].get("description") or "")[:4000],
             "status": i["fields"]["status"]["name"].lower().replace(" ", "_"), "labels": i["fields"].get("labels", []),
             "url": f"{base.rstrip('/')}/browse/{i['key']}", "created_at": i["fields"]["created"], "updated_at": i["fields"]["updated"]} for i in issues]
    newest = max((i["fields"]["updated"] for i in issues), default=cursor)
    return FetchResult(recs, newest[:16].replace("T", " ") if newest and newest != cursor else cursor, "eng")


async def fetch_posthog(config: dict, creds: dict, cursor: str | None) -> FetchResult:
    key, project = creds.get("personal_api_key"), config.get("project_id")
    if not (key and project):
        raise ValueError("posthog: personal_api_key and project_id required")
    host = config.get("host", "https://app.posthog.com")
    since = cursor or "1970-01-01T00:00:00Z"
    hogql = f"select uuid, event, distinct_id, timestamp, properties from events where timestamp > toDateTime('{since[:19].replace('T', ' ')}') order by timestamp asc limit 5000"
    async with httpx.AsyncClient(timeout=60, headers={"Authorization": f"Bearer {key}"}) as c:
        r = await c.post(f"{host}/api/projects/{project}/query/", json={"query": {"kind": "HogQLQuery", "query": hogql}})
        r.raise_for_status()
    rows = r.json().get("results", [])
    recs = [{"external_id": str(u), "event": e, "user_key": str(d), "ts": ts, "properties": p if isinstance(p, dict) else {}} for u, e, d, ts, p in rows]
    return FetchResult(recs, rows[-1][3] if rows else cursor, "events")


FETCHERS = {"intercom": fetch_intercom, "linear": fetch_linear, "jira": fetch_jira, "posthog": fetch_posthog}


async def fetch(provider: str, config: dict, creds: dict, cursor: str | None) -> FetchResult:
    fn = FETCHERS.get(provider)
    if fn is None:
        raise ValueError(f"provider '{provider}' does not support pull sync")
    return await fn(config, creds, cursor)
