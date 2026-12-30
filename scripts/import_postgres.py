"""Import a write-frozen Mongo database into an empty PostgreSQL database."""

import os
from collections import defaultdict
from hashlib import sha256
from typing import Any

from bson import BSON, DBRef, ObjectId
from bson.raw_bson import RawBSONDocument
from pymongo import MongoClient
from pymongo.database import Database
from sqlalchemy import Connection, create_engine, make_url, select, text

from core.database.graph import split_graph
from core.database.models import MODELS
from core.database.tables import metadata

type Manifest = dict[tuple[str, str], bytes]


def convert(value: Any) -> Any:
    if isinstance(value, (ObjectId, DBRef)):
        return str(value)
    if isinstance(value, list):
        return [convert(v) for v in value]
    if isinstance(value, dict):
        return {k: convert(v) for k, v in value.items()}
    return value


def read_source(db: Database[RawBSONDocument]) -> dict[tuple[str, str], bytes]:
    result = {}
    for name in sorted(db.list_collection_names()):
        result[name, ""] = b""
        for doc in db[name].find():
            key = (name, str(doc["_id"]))
            if key in result:
                raise ValueError("Ambiguous source identifier")
            result[key] = bytes(doc.raw)
    return result


def manifest(data: dict[tuple[str, str], bytes]) -> Manifest:
    return {k: sha256(v).digest() for k, v in data.items()}


def project(data: dict[tuple[str, str], bytes]) -> dict[str, list[dict[str, Any]]]:
    rows = defaultdict(list)
    for (name, key), raw in data.items():
        if not raw or name not in MODELS:
            continue
        row = MODELS[name].model_validate(convert(BSON(raw).decode())).values()
        if row["id"] != key:
            raise ValueError("Source ID mismatch")
        if name == "portfolios":
            for section in row["sections"]:
                for entry in section["entries"]:
                    entry.pop("entry_id")
                    entry.pop("bullet_ids")
            for table, items in split_graph(row).items():
                rows[table].extend(items)
        if name == "resumes":
            rows["resume_versions"].append(
                {
                    "resume_id": key,
                    "version": row["version"],
                    "snapshot": row["content"],
                    "pdf_key": row["resume_pdf_key"],
                    "created_at": row["updated_at"],
                }
            )
        rows[name].append(row)
    return rows


def import_data(conn: Connection, data: dict[tuple[str, str], bytes]) -> dict[str, int]:
    # The source archive includes unmodeled fields and empty collections.
    conn.execute(text("CREATE SCHEMA source_archive"))
    conn.execute(text("REVOKE ALL ON SCHEMA source_archive FROM PUBLIC"))
    conn.execute(
        text(
            "CREATE TABLE source_archive.documents (collection text, source_id text, raw bytea NOT NULL, PRIMARY KEY(collection,source_id))"
        )
    )
    conn.execute(
        text("INSERT INTO source_archive.documents VALUES (:name,:key,:raw)"),
        [{"name": name, "key": key, "raw": v} for (name, key), v in data.items()],
    )
    saved = {
        (n, k): bytes(b)
        for n, k, b in conn.execute(text("SELECT * FROM source_archive.documents"))
    }
    if manifest(saved) != manifest(data):
        raise ValueError("Archive checksum mismatch")
    rows = project(data)
    for table in metadata.sorted_tables:
        batch = rows[table.name]
        if batch:
            conn.execute(table.insert(), batch)

        def by_key(item: Any, columns=table.primary_key) -> tuple:
            return tuple(item[c.name] for c in columns)

        actual = conn.execute(select(table)).mappings()
        if sorted(actual, key=by_key) != sorted(batch, key=by_key):
            raise ValueError(f"Row verification failed for {table.name}")
    return {name: len(batch) for name, batch in rows.items()}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--commit",
        action="store_true",
        help="Persist the verified import after freezing writes",
    )
    args = parser.parse_args()
    url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    engine = create_engine(url, hide_parameters=True)
    with (
        MongoClient(
            os.environ["MONGODB_URI"], document_class=RawBSONDocument
        ) as client,
        engine.begin() as conn,
    ):
        db = client[os.environ["MONGODB_DATABASE"]]
        data = read_source(db)
        counts = import_data(conn, data)
        if manifest(read_source(db)) != manifest(data):
            raise ValueError("Source changed during copy")
        if not args.commit:
            conn.rollback()
    print(
        {
            "committed": args.commit,
            "collections": sum(not k for _, k in data),
            "documents": sum(bool(k) for _, k in data),
            "rows": counts,
        }
    )


if __name__ == "__main__":
    main()
