"""Schemas and non-destructive patch helpers for partial portfolio updates."""

from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from core.models.portfolio import (
    MONTH_VALUE_PATTERN,
    PortfolioSection,
    SectionEntry,
    SectionLayout,
    TagGroup,
    _format_month_value,
    normalize_sections,
)
from core.models.profile import PersonalInformation


def _validate_month_field(value: str | None, field_name: str) -> None:
    if value is not None and value != "" and not MONTH_VALUE_PATTERN.fullmatch(value):
        raise ValueError(f"{field_name} must be in YYYY-MM format")


def _derive_entry_period(entry: SectionEntry) -> str:
    if not entry.start_date or not MONTH_VALUE_PATTERN.fullmatch(entry.start_date):
        return ""
    start_label = _format_month_value(entry.start_date)
    if entry.current:
        return f"{start_label} - Present"
    if entry.end_date and MONTH_VALUE_PATTERN.fullmatch(entry.end_date):
        return f"{start_label} - {_format_month_value(entry.end_date)}"
    return ""


class PersonalInformationPatch(BaseModel):
    """Partial update for profile personal_information (omitted fields stay unchanged)."""

    full_name: str | None = None
    email: EmailStr | None = None
    phone: str | None = None
    address: str | None = None
    linkedin: str | None = None
    github: str | None = None
    website: str | None = None
    calendly_url: str | None = None

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_non_empty_and_email(self) -> PersonalInformationPatch:
        if not self.model_fields_set:
            raise ValueError("personal_information must include at least one field")
        if "email" in self.model_fields_set and self.email is None:
            raise ValueError("email cannot be null")
        return self


class BulletPatch(BaseModel):
    """Granular operation on an entry's bullets[] list."""

    op: Literal["append", "insert", "replace", "delete"]
    index: int | None = Field(default=None, ge=0)
    bullet_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    text: str | None = None

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_operation(self) -> BulletPatch:
        if self.bullet_id:
            if self.op not in ("replace", "delete") or self.index is not None:
                raise ValueError(
                    "Use a bullet ID instead of an index for replace or delete"
                )
        if self.op == "append":
            if self.index is not None:
                raise ValueError("bullet_patches append must not specify index")
            if not isinstance(self.text, str) or not self.text.strip():
                raise ValueError("bullet_patches append requires non-empty text")
        elif self.op in ("insert", "replace"):
            if self.index is None and not self.bullet_id:
                raise ValueError(f"bullet_patches {self.op} requires index")
            if not isinstance(self.text, str) or not self.text.strip():
                raise ValueError(f"bullet_patches {self.op} requires non-empty text")
        elif self.op == "delete":
            if self.index is None and not self.bullet_id:
                raise ValueError("bullet_patches delete requires index")
            if self.text is not None:
                raise ValueError("bullet_patches delete must not specify text")
        return self


class EntryPatch(BaseModel):
    """Non-destructive operation on a section's entries[] list."""

    op: Literal["patch", "replace", "append", "insert", "delete"] | None = None
    index: int | None = Field(default=None, ge=0)
    entry_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    title: str | None = None
    subtitle: str | None = None
    location: str | None = None
    period: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    current: bool | None = None
    url: str | None = None
    meta: str | None = None
    description: str | None = None
    bullets: list[str] | None = None
    bullet_patches: list[BulletPatch] | None = None

    model_config = ConfigDict(extra="forbid")

    @property
    def effective_op(self) -> Literal["patch", "replace", "append", "insert", "delete"]:
        if self.op is not None:
            return self.op
        return "patch" if self.index is not None or self.entry_id else "append"

    @model_validator(mode="after")
    def validate_operation(self) -> EntryPatch:
        op = self.effective_op
        content_fields = self.model_fields_set - {"op", "index", "entry_id"}

        if self.entry_id and (self.index is not None or op in ("insert", "append")):
            raise ValueError("Target an existing entry by ID or index")
        if op == "append" and self.index is not None:
            raise ValueError("entry_patches append must not specify index")
        if (
            op in ("patch", "replace", "insert", "delete")
            and self.index is None
            and not self.entry_id
        ):
            raise ValueError(f"entry_patches {op} requires index")
        if op == "delete" and content_fields:
            raise ValueError("entry_patches delete must not specify entry fields")

        if (
            "bullets" in self.model_fields_set
            and "bullet_patches" in self.model_fields_set
        ):
            raise ValueError("Cannot specify both bullets and bullet_patches")
        if "bullet_patches" in self.model_fields_set and not self.bullet_patches:
            raise ValueError("bullet_patches must not be empty")

        for non_null_field in (
            "title",
            "subtitle",
            "location",
            "period",
            "current",
            "meta",
            "description",
            "bullets",
        ):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                raise ValueError(f"{non_null_field} cannot be null")

        _validate_month_field(self.start_date, "start_date")
        _validate_month_field(self.end_date, "end_date")
        return self


class TagGroupPatch(BaseModel):
    """Non-destructive operation on a grouped_tags section's groups[] list."""

    op: Literal["patch", "replace", "append", "insert", "delete"] | None = None
    index: int | None = Field(default=None, ge=0)
    match_label: str | None = None
    label: str | None = None
    tags: list[str] | None = None
    add_tags: list[str] | None = None
    remove_tags: list[str] | None = None

    model_config = ConfigDict(extra="forbid")

    @property
    def effective_op(self) -> Literal["patch", "replace", "append", "insert", "delete"]:
        if self.op is not None:
            return self.op
        if self.index is not None or self.match_label is not None:
            return "patch"
        return "append"

    @model_validator(mode="after")
    def validate_operation(self) -> TagGroupPatch:
        op = self.effective_op
        content_fields = self.model_fields_set - {"op", "index", "match_label"}

        if op == "append" and (self.index is not None or self.match_label is not None):
            raise ValueError(
                "group_patches append must not specify index or match_label"
            )
        if op == "insert":
            if self.index is None or self.match_label is not None:
                raise ValueError(
                    "group_patches insert requires index and must not specify match_label"
                )
        if op in ("patch", "replace", "delete"):
            has_index = self.index is not None
            has_label = self.match_label is not None
            if has_index == has_label:
                raise ValueError(
                    f"group_patches {op} requires exactly one of index or match_label"
                )
        if op == "delete" and content_fields:
            raise ValueError("group_patches delete must not specify group fields")

        if "tags" in self.model_fields_set and (
            "add_tags" in self.model_fields_set
            or "remove_tags" in self.model_fields_set
        ):
            raise ValueError("Cannot combine tags with add_tags or remove_tags")

        for non_null_field in ("label", "tags", "add_tags", "remove_tags"):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                raise ValueError(f"{non_null_field} cannot be null")
        return self


class SectionPatch(BaseModel):
    """Non-destructive operation on a dynamic PortfolioSection."""

    op: Literal["patch", "create", "upsert", "delete"] | None = None
    id: str | None = Field(default=None, min_length=1)
    title: str | None = Field(default=None, min_length=1)
    layout: SectionLayout | None = None
    order: int | None = None
    enabled: bool | None = None
    text: str | None = None
    groups: list[TagGroup] | None = None
    entries: list[SectionEntry] | None = None
    entry_patches: list[EntryPatch] | None = None
    group_patches: list[TagGroupPatch] | None = None

    model_config = ConfigDict(extra="forbid")

    @property
    def effective_op(self) -> Literal["patch", "create", "upsert", "delete"]:
        if self.op is not None:
            return self.op
        return "patch" if self.id is not None else "create"

    @model_validator(mode="after")
    def validate_operation(self) -> SectionPatch:
        op = self.effective_op
        content_fields = self.model_fields_set - {"op", "id"}

        if self.id is not None and not self.id.strip():
            raise ValueError("section id cannot be blank")
        if self.title is not None and not self.title.strip():
            raise ValueError("section title cannot be blank")

        if op in ("patch", "upsert", "delete") and not self.id:
            raise ValueError(f"section {op} requires id")
        if op == "delete" and content_fields:
            raise ValueError("section delete must not specify other fields")
        if op == "create" and (self.title is None or self.layout is None):
            raise ValueError("section create requires title and layout")

        if (
            "entries" in self.model_fields_set
            and "entry_patches" in self.model_fields_set
        ):
            raise ValueError("Cannot specify both entries and entry_patches")
        if (
            "groups" in self.model_fields_set
            and "group_patches" in self.model_fields_set
        ):
            raise ValueError("Cannot specify both groups and group_patches")
        if "entry_patches" in self.model_fields_set and not self.entry_patches:
            raise ValueError("entry_patches must not be empty")
        if "group_patches" in self.model_fields_set and not self.group_patches:
            raise ValueError("group_patches must not be empty")

        for non_null_field in (
            "title",
            "layout",
            "order",
            "enabled",
            "text",
            "groups",
            "entries",
        ):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                raise ValueError(f"{non_null_field} cannot be null")
        return self


class PortfolioPartialUpdate(BaseModel):
    """Top-level payload for MCP update_portfolio partial updates."""

    personal_information: PersonalInformationPatch | None = None
    life_story: str | None = None
    sections: list[SectionPatch] | None = None

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_has_updates(self) -> PortfolioPartialUpdate:
        if not self.model_fields_set:
            raise ValueError(
                "Provide at least one of personal_information, life_story, or sections"
            )
        if "personal_information" in self.model_fields_set:
            if self.personal_information is None:
                raise ValueError("personal_information cannot be null")
        if "sections" in self.model_fields_set:
            if not self.sections:
                raise ValueError("sections must be a non-empty list")
        return self


def build_patched_personal_information(
    current: PersonalInformation | None,
    patch: PersonalInformationPatch,
) -> PersonalInformation:
    """Merge partial fields into PersonalInformation without clobbering omitted keys."""
    if current is None:
        raise ValueError("Profile has no personal_information to patch")
    merged = current.model_dump()
    for field_name in patch.model_fields_set:
        merged[field_name] = getattr(patch, field_name)
    return PersonalInformation.model_validate(merged)


def _apply_bullet_patches(bullets: list[str], patches: list[BulletPatch]) -> list[str]:
    result = list(bullets)
    for bp in patches:
        if bp.op == "append":
            if bp.text is None:
                raise ValueError("bullet_patches append requires text")
            result.append(bp.text)
        elif bp.op == "insert":
            if bp.index is None or bp.text is None:
                raise ValueError("bullet_patches insert requires index and text")
            if bp.index > len(result):
                raise ValueError(
                    f"bullet index {bp.index} out of range (len={len(result)})"
                )
            result.insert(bp.index, bp.text)
        elif bp.op == "replace":
            if bp.index is None or bp.text is None:
                raise ValueError("bullet_patches replace requires index and text")
            if bp.index >= len(result):
                raise ValueError(
                    f"bullet index {bp.index} out of range (len={len(result)})"
                )
            result[bp.index] = bp.text
        elif bp.op == "delete":
            if bp.index is None:
                raise ValueError("bullet_patches delete requires index")
            if bp.index >= len(result):
                raise ValueError(
                    f"bullet index {bp.index} out of range (len={len(result)})"
                )
            result.pop(bp.index)
    return result


def _entry_data_from_patch(patch: EntryPatch) -> dict[str, object]:
    ignored = {"op", "index", "bullet_patches", "entry_id"}
    data: dict[str, object] = {}
    for field_name in patch.model_fields_set - ignored:
        value = getattr(patch, field_name)
        if field_name in ("start_date", "end_date") and value == "":
            value = None
        data[field_name] = value
    return data


def _apply_entry_patches(
    entries: list[SectionEntry], patches: list[EntryPatch]
) -> list[SectionEntry]:
    result = [entry.model_copy(deep=True) for entry in entries]
    for ep in patches:
        if ep.entry_id:
            index = next(
                (i for i, e in enumerate(result) if e.entry_id == ep.entry_id), None
            )
            if index is None:
                raise ValueError("Unknown portfolio entry ID")
            ep = ep.model_copy(update={"index": index})
        op = ep.effective_op
        if op == "append":
            data = _entry_data_from_patch(ep)
            if ep.bullet_patches:
                data["bullets"] = _apply_bullet_patches([], ep.bullet_patches)
            result.append(SectionEntry.model_validate(data))
        elif op == "insert":
            if ep.index is None or ep.index > len(result):
                raise ValueError(
                    f"entry index {ep.index} out of range (len={len(result)})"
                )
            data = _entry_data_from_patch(ep)
            if ep.bullet_patches:
                data["bullets"] = _apply_bullet_patches([], ep.bullet_patches)
            result.insert(ep.index, SectionEntry.model_validate(data))
        elif op == "replace":
            if ep.index is None or ep.index >= len(result):
                raise ValueError(
                    f"entry index {ep.index} out of range (len={len(result)})"
                )
            data = _entry_data_from_patch(ep)
            if ep.bullet_patches:
                data["bullets"] = _apply_bullet_patches([], ep.bullet_patches)
            data["entry_id"] = result[ep.index].entry_id
            result[ep.index] = SectionEntry.model_validate(data)
        elif op == "patch":
            if ep.index is None or ep.index >= len(result):
                raise ValueError(
                    f"entry index {ep.index} out of range (len={len(result)})"
                )
            existing = result[ep.index]
            merged = existing.model_dump()
            patch_data = _entry_data_from_patch(ep)
            merged.update(patch_data)
            if (
                "period" not in ep.model_fields_set
                and any(
                    f in ep.model_fields_set
                    for f in ("start_date", "end_date", "current")
                )
                and existing.period == _derive_entry_period(existing)
            ):
                merged["period"] = ""
            if ep.bullet_patches:
                from uuid import uuid4

                ids = list(existing.bullet_ids)
                texts = list(existing.bullets)
                for change in ep.bullet_patches:
                    if change.bullet_id:
                        if change.bullet_id not in ids:
                            raise ValueError("Unknown bullet ID")
                        change = change.model_copy(
                            update={"index": ids.index(change.bullet_id)}
                        )
                    texts = _apply_bullet_patches(texts, [change])
                    if change.op == "append":
                        ids.append(uuid4().hex)
                    elif change.op == "insert" and change.index is not None:
                        ids.insert(change.index, uuid4().hex)
                    elif change.op == "delete" and change.index is not None:
                        ids.pop(change.index)
                merged.update(bullet_ids=ids, bullets=texts)
            result[ep.index] = SectionEntry.model_validate(merged)
        elif op == "delete":
            if ep.index is None or ep.index >= len(result):
                raise ValueError(
                    f"entry index {ep.index} out of range (len={len(result)})"
                )
            result.pop(ep.index)
    return result


def _resolve_group_index(groups: list[TagGroup], gp: TagGroupPatch) -> int:
    if gp.index is not None:
        if gp.index >= len(groups):
            raise ValueError(f"group index {gp.index} out of range (len={len(groups)})")
        return gp.index
    if gp.match_label is not None:
        for idx, grp in enumerate(groups):
            if grp.label == gp.match_label:
                return idx
        raise ValueError(f"Tag group '{gp.match_label}' not found")
    raise ValueError("group target requires index or match_label")


def _apply_tag_deltas(tags: list[str], gp: TagGroupPatch) -> list[str]:
    result = list(tags)
    if gp.add_tags:
        existing_set = set(result)
        for tag in gp.add_tags:
            cleaned = tag.strip()
            if cleaned and cleaned not in existing_set:
                result.append(cleaned)
                existing_set.add(cleaned)
    if gp.remove_tags:
        remove_set = {t.strip() for t in gp.remove_tags}
        result = [t for t in result if t.strip() not in remove_set]
    return result


def _apply_group_patches(
    groups: list[TagGroup], patches: list[TagGroupPatch]
) -> list[TagGroup]:
    result = [group.model_copy(deep=True) for group in groups]
    for gp in patches:
        op = gp.effective_op
        if op == "append":
            tags = list(gp.tags) if gp.tags is not None else _apply_tag_deltas([], gp)
            result.append(TagGroup(label=gp.label or "", tags=tags))
        elif op == "insert":
            if gp.index is None or gp.index > len(result):
                raise ValueError(
                    f"group index {gp.index} out of range (len={len(result)})"
                )
            tags = list(gp.tags) if gp.tags is not None else _apply_tag_deltas([], gp)
            result.insert(gp.index, TagGroup(label=gp.label or "", tags=tags))
        elif op == "replace":
            idx = _resolve_group_index(result, gp)
            tags = list(gp.tags) if gp.tags is not None else _apply_tag_deltas([], gp)
            result[idx] = TagGroup(label=gp.label or "", tags=tags)
        elif op == "patch":
            idx = _resolve_group_index(result, gp)
            existing = result[idx]
            new_label = (
                gp.label
                if "label" in gp.model_fields_set and gp.label is not None
                else existing.label
            )
            if "tags" in gp.model_fields_set and gp.tags is not None:
                new_tags = list(gp.tags)
            else:
                new_tags = _apply_tag_deltas(existing.tags, gp)
            result[idx] = TagGroup(label=new_label, tags=new_tags)
        elif op == "delete":
            idx = _resolve_group_index(result, gp)
            result.pop(idx)
    return result


def _build_new_section(
    patch: SectionPatch,
    default_order: int,
) -> PortfolioSection:
    if patch.title is None or patch.layout is None:
        raise ValueError("Creating a section requires title and layout")
    section_id = patch.id.strip() if patch.id else uuid4().hex[:12]
    groups = (
        _apply_group_patches([], patch.group_patches)
        if patch.group_patches
        else list(patch.groups or [])
    )
    entries = (
        _apply_entry_patches([], patch.entry_patches)
        if patch.entry_patches
        else list(patch.entries or [])
    )
    return PortfolioSection(
        id=section_id,
        title=patch.title.strip(),
        layout=patch.layout,
        order=patch.order
        if "order" in patch.model_fields_set and patch.order is not None
        else default_order,
        enabled=patch.enabled
        if "enabled" in patch.model_fields_set and patch.enabled is not None
        else True,
        text=patch.text
        if "text" in patch.model_fields_set and patch.text is not None
        else "",
        groups=groups,
        entries=entries,
    )


def apply_section_patches(
    sections: list[PortfolioSection],
    patches: list[SectionPatch],
) -> list[PortfolioSection]:
    """Apply non-destructive section patches and return normalized sections."""
    working = [section.model_copy(deep=True) for section in sections]
    reordered_ids: set[str] = set()

    for patch in patches:
        op = patch.effective_op
        existing_idx = next(
            (i for i, sec in enumerate(working) if patch.id and sec.id == patch.id),
            None,
        )

        if op == "delete":
            if existing_idx is None:
                raise ValueError(f"Section '{patch.id}' not found")
            working.pop(existing_idx)
            continue

        if op == "create":
            if existing_idx is not None:
                raise ValueError(f"Section '{patch.id}' already exists")
            next_order = max((s.order for s in working), default=-1) + 1
            created = _build_new_section(patch, default_order=next_order)
            if "order" in patch.model_fields_set:
                reordered_ids.add(created.id)
            working.append(created)
            continue

        if op == "upsert" and existing_idx is None:
            next_order = max((s.order for s in working), default=-1) + 1
            created = _build_new_section(patch, default_order=next_order)
            if "order" in patch.model_fields_set:
                reordered_ids.add(created.id)
            working.append(created)
            continue

        if existing_idx is None:
            raise ValueError(f"Section '{patch.id}' not found")

        existing = working[existing_idx]
        update_data: dict[str, object] = {}
        for field_name in (
            "title",
            "layout",
            "order",
            "enabled",
            "text",
            "groups",
            "entries",
        ):
            if field_name in patch.model_fields_set:
                value = getattr(patch, field_name)
                if field_name == "title" and isinstance(value, str):
                    value = value.strip()
                update_data[field_name] = value

        if "order" in patch.model_fields_set:
            reordered_ids.add(existing.id)
        if patch.entry_patches:
            update_data["entries"] = _apply_entry_patches(
                existing.entries, patch.entry_patches
            )
        if patch.group_patches:
            update_data["groups"] = _apply_group_patches(
                existing.groups, patch.group_patches
            )

        merged = existing.model_dump()
        merged.update(update_data)
        working[existing_idx] = PortfolioSection.model_validate(merged)

    reordered = [
        section.model_copy(update={"order": idx})
        for idx, (_, section) in enumerate(
            sorted(
                enumerate(working),
                key=lambda pair: (
                    pair[1].order,
                    0 if pair[1].id in reordered_ids else 1,
                    pair[0],
                ),
            )
        )
    ]
    return normalize_sections(reordered)
