"""Split ordered portfolio sections into evidence rows and assemble the API view."""

from collections import defaultdict
from datetime import datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from core.utils.bullet_quality import audit_bullet

type Row = dict[str, Any]


def evidence_id(owner: str, kind: str, key: str) -> str:
    return uuid5(NAMESPACE_URL, f"yarba/{owner}/{kind}/{key}").hex


def split_graph(portfolio: Row) -> dict[str, list[Row]]:
    pid = portfolio["id"]
    sources: dict[str, Row] = {}
    entries = []
    bullets = []
    for section in portfolio["sections"]:
        sid = section["id"]
        for pos, item in enumerate(section.pop("entries", [])):
            key = item.pop("source_key", None)
            source = evidence_id(pid, "source", key or "")
            when = item.pop("synced_at", None)
            sources[source] = {
                "id": source,
                "portfolio_id": pid,
                "source_key": key,
                "synced_at": datetime.fromisoformat(when) if when else None,
            }
            eid = item.pop("entry_id", None) or evidence_id(
                pid, "entry", f"{sid}/{pos}"
            )
            ids = item.pop("bullet_ids", [])
            texts = item.pop("bullets", [])
            if ids and len(ids) != len(texts):
                raise ValueError("Bullet IDs must correspond to bullets")
            for index, body in enumerate(texts):
                bid = ids[index] if ids else evidence_id(eid, "bullet", str(index))
                bullets.append(
                    {
                        "id": bid,
                        "entry_id": eid,
                        "position": index,
                        "body": body,
                        "quality": audit_bullet(body)["score"],
                    }
                )
            entries.append(
                {
                    "id": eid,
                    "source_id": source,
                    "section_id": sid,
                    "position": pos,
                    "details": item,
                }
            )
    return {
        "career_sources": list(sources.values()),
        "career_entries": entries,
        "career_bullets": bullets,
    }


def assemble_graph(
    portfolios: list[Row], sources: list[Row], entries: list[Row], bullets: list[Row]
) -> None:
    sections = {(p["id"], s["id"]): s for p in portfolios for s in p["sections"]}
    by_source = {s["id"]: s for s in sources}
    by_entry: dict[str, list[Row]] = defaultdict(list)
    for b in sorted(bullets, key=lambda b: b["position"]):
        by_entry[b["entry_id"]].append(b)
    for e in sorted(entries, key=lambda e: e["position"]):
        source = by_source[e["source_id"]]
        section = sections[source["portfolio_id"], e["section_id"]]
        lines = by_entry[e["id"]]
        section.setdefault("entries", []).append(
            dict(
                **e["details"],
                entry_id=e["id"],
                source_key=source["source_key"],
                synced_at=source["synced_at"],
                bullets=[b["body"] for b in lines],
                bullet_ids=[b["id"] for b in lines],
            )
        )
