from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from backend.constants import (
    ENTRY_NAME_MAX_LENGTH,
    TAG_NAME_MAX_LENGTH,
)
from backend.type_defs import id_type, tag_type
from backend.utils.common import utcnow


class MetadataField(BaseModel):
    key: str
    value: str


class EntryTheme(BaseModel):
    bg_color: Optional[str] = None
    font_color: Optional[str] = None
    audio: Optional[id_type] = None
    # Seconds into the background audio to start (and loop back to) in the reader.
    audio_start: Optional[int] = Field(default=None, ge=0)


class Entry(BaseModel):
    id: id_type
    journal_id: id_type
    tags: list[tag_type] = Field(default_factory=list)
    name: Optional[str] = None
    timezone: Optional[str] = None
    body: Any = Field(default_factory=dict)
    custom_metadata: list[MetadataField] = Field(default_factory=list)
    theme: Optional[EntryTheme] = None
    media_refs: list[str] = Field(default_factory=list)
    date_created: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    is_deleted: bool = False
    deleted_at: Optional[datetime] = None
    deleted_from_workspace_id: Optional[id_type] = None
    deleted_from_journal_id: Optional[id_type] = None
    binned_with_container: bool = False


class EntryCreate(BaseModel):
    tags: list[tag_type] = Field(..., min_length=0)
    body: Any = Field(default_factory=dict)  # Quill Delta JSON object
    custom_metadata: list[MetadataField] = Field(default_factory=list)
    theme: Optional[EntryTheme] = None
    date_created: Optional[datetime] = None  # defaults to utcnow server-side
    name: Optional[str] = None
    timezone: Optional[str] = Field(None, min_length=1, max_length=64)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[tag_type]) -> list[tag_type]:
        cleaned = [t.strip() for t in v if t.strip()]
        if not cleaned:
            return []
        for tag in cleaned:
            if len(tag) > TAG_NAME_MAX_LENGTH:
                raise ValueError(f"Tag exceeds maximum length of {TAG_NAME_MAX_LENGTH}")
        return cleaned

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: Optional[EntryTheme]) -> Optional[EntryTheme]:
        if v is None:
            return v
        if v.bg_color is not None and not v.bg_color.startswith("#"):
            raise ValueError("bg_color must be a valid hex color")
        if v.font_color is not None and not v.font_color.startswith("#"):
            raise ValueError("font_color must be a valid hex color")
        return v


class EntryUpdateRequest(BaseModel):
    updated_at: datetime = Field(default_factory=utcnow)
    tags: Optional[list[tag_type]] = None
    date_created: Optional[datetime] = None
    body: Optional[Any] = None
    custom_metadata: Optional[list[MetadataField]] = None
    theme: Optional[EntryTheme] = None
    name: Optional[str] = Field(None, min_length=0, max_length=ENTRY_NAME_MAX_LENGTH)
    timezone: Optional[str] = Field(None, min_length=1, max_length=64)
    media_refs: Optional[list[str]] = None

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: Optional[list[tag_type]]) -> Optional[list[tag_type]]:
        if v is None:
            return v
        cleaned = [t.strip() for t in v if t.strip()]
        if not cleaned:
            return []
        for tag in cleaned:
            if len(tag) > TAG_NAME_MAX_LENGTH:
                raise ValueError(f"Tag exceeds maximum length of {TAG_NAME_MAX_LENGTH}")
        return cleaned

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: Optional[EntryTheme]) -> Optional[EntryTheme]:
        if v is None:
            return v
        if v.bg_color is not None and not v.bg_color.startswith("#"):
            raise ValueError("bg_color must be a valid hex color")
        if v.font_color is not None and not v.font_color.startswith("#"):
            raise ValueError("font_color must be a valid hex color")
        return v


class EntrySearchRequest(BaseModel):
    q: Optional[str] = None
    journal_id: Optional[id_type] = None
    workspace_id: Optional[id_type] = None
    tags: Optional[list[tag_type]] = None
    # "all": entry must have every tag (AND); "any": at least one (OR)
    tag_mode: Literal["all", "any"] = "all"
    name: Optional[str] = None
    from_date: Optional[datetime] = None
    to_date: Optional[datetime] = None


class EntrySearch(BaseModel):
    q: Optional[str] = None
    journal_id: Optional[id_type] = None
    workspace_id: Optional[id_type] = None
    tags: Optional[list[tag_type]] = None
    # "all": entry must have every tag (AND); "any": at least one (OR)
    tag_mode: Literal["all", "any"] = "all"
    name: Optional[str] = None
    from_date: Optional[datetime] = None
    to_date: Optional[datetime] = None


class EntryUpdate(BaseModel):
    tags: Optional[Any] = None
    body: Optional[Any] = None
    name: Optional[str] = Field(None, min_length=0, max_length=ENTRY_NAME_MAX_LENGTH)
    custom_metadata: Optional[Any] = None
    theme: Optional[Any] = None
    timezone: Optional[str] = Field(None, min_length=1, max_length=64)
    date_created: Optional[datetime] = None
    media_refs: Optional[Any] = None
    updated_at: datetime = Field(default_factory=utcnow)


class EntryPreview(BaseModel):
    id: id_type
    journal_id: id_type
    tags: list[tag_type]
    name: Optional[str]
    date_created: datetime
    updated_at: datetime
    # So the journal list can show each entry in its own colours
    theme: Optional[EntryTheme] = None


class EntryMoveRequest(BaseModel):
    journal_id: id_type


class EntryMove(BaseModel):
    journal_id: id_type
    updated_at: datetime = Field(default_factory=utcnow)


class EntryRestoreRequest(BaseModel):
    workspace_id: id_type
    journal_id: id_type


class BinCountOut(BaseModel):
    count: int


class EntrySoftDelete(BaseModel):
    is_deleted: bool = True
    deleted_at: datetime = Field(default_factory=utcnow)
    deleted_from_workspace_id: id_type
    deleted_from_journal_id: id_type
    binned_with_container: bool = False
    updated_at: datetime = Field(default_factory=utcnow)


class EntryRestore(BaseModel):
    is_deleted: bool = False
    journal_id: id_type
    deleted_at: None = None
    deleted_from_workspace_id: None = None
    deleted_from_journal_id: None = None
    binned_with_container: bool = False
    updated_at: datetime = Field(default_factory=utcnow)


class EntryOut(BaseModel):
    id: id_type
    journal_id: id_type
    tags: list[tag_type]
    name: Optional[str]
    timezone: Optional[str]
    body: Any
    custom_metadata: list[MetadataField]
    theme: Optional[EntryTheme]
    media_refs: list[str]
    date_created: datetime
    updated_at: datetime
    is_deleted: bool = False
    deleted_at: Optional[datetime] = None
    deleted_from_workspace_id: Optional[id_type] = None
    deleted_from_journal_id: Optional[id_type] = None


class BinEntryOut(EntryOut):
    """A binned entry plus where it came from, for the bin view."""

    binned_with_container: bool = False
    original_journal_name: Optional[str] = None
    # The original journal's *current* workspace (it may have moved since).
    original_workspace_id: Optional[id_type] = None
    original_workspace_name: Optional[str] = None
    # True when the original journal was binned: "restore to original" is
    # unavailable, but the whole journal can be restored.
    original_journal_deleted: bool = False


class EntryVersionOut(BaseModel):
    id: id_type
    entry_id: id_type
    created_at: datetime
    body: Any
    tags: list[str]
    media_refs: list[str]
    # None on versions recorded before full snapshots ("not recorded").
    name: Optional[str] = None
    custom_metadata: Optional[list[MetadataField]] = None
    theme: Optional[EntryTheme] = None
    date_created: Optional[datetime] = None
    timezone: Optional[str] = None


# ── Checkout / autosave / commit ──────────────────────────────────────────────

CLIENT_ID_MAX_LENGTH = 64
CLIENT_LABEL_MAX_LENGTH = 120


class EntryCheckoutRequest(BaseModel):
    # Generated by the client per page load; identifies the checkout holder.
    client_id: str = Field(..., min_length=1, max_length=CLIENT_ID_MAX_LENGTH)
    client_label: Optional[str] = Field(None, max_length=CLIENT_LABEL_MAX_LENGTH)
    # Take the checkout from another client (their draft is committed first).
    force: bool = False


class EntryCheckoutHolder(BaseModel):
    client_id: str
    client_label: Optional[str] = None
    checked_out_at: datetime
    last_saved_at: datetime


class EntryCheckoutOut(BaseModel):
    """The working copy to edit (the draft) and the caller's checkout."""

    entry: EntryOut
    rev: int
    holder: EntryCheckoutHolder


class EntryCheckoutStatus(BaseModel):
    holder: Optional[EntryCheckoutHolder] = None


class EntryDraftSaveRequest(EntryUpdateRequest):
    """An autosave. Fields left None keep the draft's current value; the
    editor sends its full state each time."""

    client_id: str = Field(..., min_length=1, max_length=CLIENT_ID_MAX_LENGTH)
    # Increases with every save from this client; older ones are ignored.
    rev: int = Field(..., ge=1)


class EntryDraftSaveOut(BaseModel):
    rev: int
    saved_at: datetime
    # True when this save was older than one already applied, so it was ignored.
    stale: bool = False


class EntryCommitRequest(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=CLIENT_ID_MAX_LENGTH)
