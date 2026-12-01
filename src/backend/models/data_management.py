from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, Field

from backend.constants import APP_VERSION
from backend.models.entry import Entry, EntryTheme, MetadataField
from backend.models.journal import Journal
from backend.models.media import Media
from backend.models.tag import Tag
from backend.models.user import User
from backend.models.workspace import Workspace
from backend.type_defs import ExportStatus, ImportStatus
from backend.utils.common import utcnow

# Export Schemas


class ExportStatistics(BaseModel):
    workspaces_exported: int = 0
    journals_exported: int = 0
    entries_exported: int = 0
    tags_exported: int = 0
    media_exported: int = 0


class ExportResponse(BaseModel):
    """Response from export operation"""

    status: ExportStatus
    statistics: ExportStatistics
    filename: str
    message: Optional[str] = None
    timestamp: datetime


# Import from Encrypted Dump Schemas


class ImportEncryptedResponse(BaseModel):
    """Response from encrypted import operation"""

    status: ImportStatus
    message: str
    workspaces_imported: int = 0
    journals_imported: int = 0
    entries_imported: int = 0
    tags_imported: int = 0
    skipped: int = 0
    errors: List[str] = Field(default_factory=list)


class UserDataDump(BaseModel):
    version: str = APP_VERSION
    exported_at: datetime = Field(default_factory=utcnow)
    user: DumpUser
    workspaces: list[DumpWorkspace]
    journals: list[DumpJournal]
    entries: list[DumpEntry]
    tags: list[DumpTag]
    media: list[DumpMedia]
    # Saved versions of entries with "track versions" on. Defaulted so dumps
    # from before it was exported still load.
    entry_versions: list[DumpEntryVersion] = Field(default_factory=list)


# Dump Structure Models (internal representation)


class DumpUser(User):
    """User data in dump format"""


class DumpWorkspace(Workspace):
    """Workspace data in dump format"""


class DumpJournal(Journal):
    """Journal data in dump format"""


class DumpEntry(Entry):
    """Entry data in dump format"""


class DumpEntryVersion(BaseModel):
    """A saved snapshot of an entry. The fields after media_refs are absent
    from older dumps (and NULL on versions recorded before they existed)."""

    id: str
    entry_id: str
    created_at: datetime
    body: Any = ""
    tags: list[str] = Field(default_factory=list)
    media_refs: list[str] = Field(default_factory=list)
    name: Optional[str] = None
    custom_metadata: Optional[list[MetadataField]] = None
    theme: Optional[EntryTheme] = None
    date_created: Optional[datetime] = None
    timezone: Optional[str] = None


class DumpTag(Tag):
    """Tag data in dump format"""


class DumpMedia(Media):
    """Media metadata in dump format"""

    content_base64: Optional[str] = None


class DumpMeta(BaseModel):
    """Metadata for the dump"""

    version: str = APP_VERSION
    exported_at: datetime = Field(default_factory=utcnow)
    user_id: str
    username: Optional[str] = None
    workspaces_count: int = 0
    journals_count: int = 0
    entries_count: int = 0
    tags_count: int = 0
    media_count: int = 0
