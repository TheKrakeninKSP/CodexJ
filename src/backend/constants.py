import os
import sys
from pathlib import Path

from backend.settings import ColorTheme
from backend.utils import addressing

APP_VERSION = "2.2.3"
HOST = "127.0.0.1"
PORT = 8128

BASE_PATH = addressing.get_project_root()
MEDIA_PATH = os.path.join(BASE_PATH, "media")
os.makedirs(MEDIA_PATH, exist_ok=True)
DUMPS_PATH = os.path.join(BASE_PATH, "dumps")
os.makedirs(DUMPS_PATH, exist_ok=True)
DEPS_PATH = os.path.join(BASE_PATH, "deps")
os.makedirs(DEPS_PATH, exist_ok=True)
RESOURCES_PATH = os.path.join(BASE_PATH, "resources")
os.makedirs(RESOURCES_PATH, exist_ok=True)
STATIC_PATH = addressing.get_resource_path(
    dev_path=RESOURCES_PATH, resource_name="static"
)
MIGRATIONS_PATH = addressing.get_resource_path(
    dev_path=os.path.join("src", "backend"), resource_name="migrations"
)

DB_PATH = os.path.join(BASE_PATH, "codexj.db")
SQLITE_DB_URL = f"sqlite:///{Path(DB_PATH).as_posix()}"
# Latest DB snapshot for external backup tools (restic) - see RESTIC-README.md.
# Created on demand by utils/db_backup.py, not at import.
BACKUP_PATH = os.path.join(BASE_PATH, "backup")

USER_TABLE_NAME = "user"
WORKSPACE_TABLE_NAME = "workspace"
JOURNAL_TABLE_NAME = "journal"
ENTRY_TABLE_NAME = "entry"
ENTRY_VERSION_TABLE_NAME = "entry_version"
ENTRY_DRAFT_TABLE_NAME = "entry_draft"
TAG_TABLE_NAME = "tag"
MEDIA_TABLE_NAME = "media"

# SingleFile CLI binary
single_file_exe_name = "single-file.exe" if sys.platform == "win32" else "single-file"
SINGLE_FILE = addressing.get_resource_path(
    dev_path=DEPS_PATH, resource_name=single_file_exe_name
)
fpcalc_exe_name = "fpcalc.exe" if sys.platform == "win32" else "fpcalc"
FPCALC = addressing.get_resource_path(dev_path=DEPS_PATH, resource_name=fpcalc_exe_name)
# Song tagging (yt-dlp). Optional bundled copies fetched by build.py; the code falls back
# to PATH when they're absent.
_exe_suffix = ".exe" if sys.platform == "win32" else ""
FFMPEG = addressing.get_resource_path(
    dev_path=DEPS_PATH, resource_name=f"ffmpeg{_exe_suffix}"
)
DENO = addressing.get_resource_path(
    dev_path=DEPS_PATH, resource_name=f"deno{_exe_suffix}"
)


ENTRY_NAME_MAX_LENGTH = 256
TAG_NAME_MAX_LENGTH = 256
JOURNAL_NAME_MAX_LENGTH = 256
JOURNAL_DESCRIPTION_MAX_LENGTH = 512
WORKSPACE_NAME_MAX_LENGTH = 128

USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 64
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128

DEFAULT_COLOR_THEME = ColorTheme.light
DEFAULT_WORKSPACE_NAME = "Workspace A"
