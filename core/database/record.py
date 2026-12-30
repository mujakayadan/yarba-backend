"""Records with public 24-character identifiers and SQLAlchemy table metadata."""

from __future__ import annotations

import re
from datetime import UTC
from secrets import token_hex
from typing import Any, ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, GetCoreSchemaHandler
from pydantic_core import core_schema
from sqlalchemy import ColumnElement, DateTime, Table, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from core.database import tables
from core.database.graph import assemble_graph, split_graph
from core.database.init import engine


class RecordId(str):
    def __new__(cls, value: object = None) -> Self:
        key = token_hex(12) if value is None else str(value).lower()
        if not re.fullmatch("[0-9a-f]{24}", key):
            raise ValueError("Invalid record ID")
        return super().__new__(cls, key)

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source: type, handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema(pattern="^[a-fA-F0-9]{24}$")
        )


class Record(BaseModel):
    table: ClassVar[Table]
    model_config = ConfigDict(populate_by_name=True)
    id: RecordId = Field(default_factory=RecordId, alias="_id")

    def values(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        for column in self.table.c:
            if (
                isinstance(column.type, DateTime)
                and (dt := getattr(self, column.name)) is not None
            ):
                data[column.name] = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        return {column.name: data[column.name] for column in self.table.c}

    @classmethod
    def find(cls, *filters: Any) -> Query[Self]:
        return Query(cls, *filters)

    @classmethod
    async def find_one(cls, *filters: Any, sort: Any = None) -> Self | None:
        query = cls.find(*filters)
        if sort:
            query.sort(sort)
        records = await query.limit(1).to_list()
        return records[0] if records else None

    @classmethod
    async def get(cls, key: object) -> Self | None:
        return await cls.find_one(cls.table.c.id == str(key))

    @classmethod
    async def insert_many(cls, records: list[Self]) -> None:
        if records:
            async with engine.begin() as conn:
                await conn.execute(
                    cls.table.insert(), [record.values() for record in records]
                )

    async def insert(self) -> Self:
        return await self._write(True)

    async def save(self) -> Self:
        return await self._write(False)

    async def _write(self, new: bool) -> Self:
        data = self.values()
        async with engine.begin() as conn:
            graph = split_graph(data) if self.table is tables.portfolios else None
            if (
                self.table is tables.job_applications
                and data["submitted_at"]
                and data["resume_id"]
                and not data["resume_version"]
            ):
                resumes = tables.resumes
                version = await conn.scalar(
                    select(resumes.c.version)
                    .where(
                        resumes.c.id == data["resume_id"],
                        resumes.c.user_id == data["user_id"],
                    )
                    .with_for_update()
                )
                if version is None:
                    raise ValueError("Missing application resume")
                data["resume_version"] = version
                self.resume_version = version
            if new:
                await conn.execute(self.table.insert().values(data))
            else:
                result = await conn.execute(
                    self.table.update().where(self.table.c.id == self.id).values(data)
                )
                if not result.rowcount:
                    raise ValueError("Record no longer exists")
            if graph is not None:
                sources = tables.career_sources
                await conn.execute(
                    sources.delete().where(sources.c.portfolio_id == self.id)
                )
                for name, items in graph.items():
                    if items:
                        await conn.execute(tables.metadata.tables[name].insert(), items)
                assemble_graph(
                    [data], **{k.removeprefix("career_"): v for k, v in graph.items()}
                )
                self.sections = type(self).model_validate(data).sections
            if self.table is tables.resumes:
                await freeze(conn, data)
        return self

    async def set(self, values: dict[str, Any]) -> None:
        for key, value in values.items():
            setattr(self, key, value)
        await self.find(self.table.c.id == self.id).update_many(
            {k: v for k, v in self.values().items() if k in values}
        )

    async def delete(self) -> None:
        await self.find(self.table.c.id == self.id).delete()


async def freeze(conn: AsyncConnection, data: dict[str, Any]) -> None:
    await conn.execute(
        insert(tables.resume_versions)
        .values(
            resume_id=data["id"],
            version=data["version"],
            snapshot=data["content"],
            pdf_key=data["resume_pdf_key"],
            created_at=data["updated_at"],
        )
        .on_conflict_do_nothing()
    )


async def load_graph(conn: AsyncConnection, rows: list[dict[str, Any]]) -> None:
    sources, entries, bullets = (
        tables.career_sources,
        tables.career_entries,
        tables.career_bullets,
    )

    async def fetch(table: Table, condition: Any) -> list[dict[str, Any]]:
        result = await conn.execute(select(table).where(condition))
        return [dict(r) for r in result.mappings()]

    s = await fetch(sources, sources.c.portfolio_id.in_([r["id"] for r in rows]))
    e = await fetch(entries, entries.c.source_id.in_([r["id"] for r in s]))
    b = await fetch(bullets, bullets.c.entry_id.in_([r["id"] for r in e]))
    assemble_graph(rows, s, e, b)


class Query[T: Record]:
    def __init__(self, model: type[T], *filters: Any):
        self.model = model
        self.table = model.table
        self.conditions = []
        for item in filters:
            if not isinstance(item, dict):
                self.conditions.append(item)
                continue
            for name, value in item.items():
                col = self.table.c["id" if name == "_id" else name]
                self.conditions.append(
                    value if isinstance(value, ColumnElement) else col == value
                )
        self.statement = select(self.table).where(*self.conditions)

    def sort(self, order: Any) -> Self:
        for key in order if isinstance(order, list) else [order]:
            field, direction = (
                (key.lstrip("-"), -1 if key.startswith("-") else 1)
                if isinstance(key, str)
                else key
            )
            col = self.table.c[field]
            self.statement = self.statement.order_by(
                col.desc() if direction < 0 else col.asc()
            )
        return self

    def limit(self, n: int) -> Self:
        self.statement = self.statement.limit(n)
        return self

    def skip(self, n: int) -> Self:
        self.statement = self.statement.offset(n)
        return self

    async def rows(self) -> list[dict[str, Any]]:
        async with engine.connect() as conn:
            if self.table is tables.portfolios:
                await conn.execution_options(isolation_level="REPEATABLE READ")
            rows = [dict(r) for r in (await conn.execute(self.statement)).mappings()]
            if self.table is tables.portfolios and rows:
                await load_graph(conn, rows)
            return rows

    async def to_list(self, length: int | None = None) -> list[T]:
        if length is not None:
            self.limit(length)
        return [self.model.model_validate(r) for r in await self.rows()]

    async def count(self) -> int:
        async with engine.connect() as conn:
            return int(
                await conn.scalar(
                    self.statement.order_by(None).with_only_columns(
                        func.count(), maintain_column_froms=True
                    )
                )
                or 0
            )

    async def delete(self) -> None:
        async with engine.begin() as conn:
            await conn.execute(self.table.delete().where(*self.conditions))

    async def update_many(self, values: dict[str, Any]) -> int:
        async with engine.begin() as conn:
            return (
                await conn.execute(
                    self.table.update().where(*self.conditions).values(values)
                )
            ).rowcount

    async def update_returning(self, values: dict[str, Any]) -> dict[str, Any] | None:
        async with engine.begin() as conn:
            result = await conn.execute(
                self.table.update()
                .where(*self.conditions)
                .values(values)
                .returning(self.table)
            )
            row = result.mappings().one_or_none()
            return dict(row) if row else None
