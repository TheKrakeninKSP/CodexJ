import itertools
import json as json_module
import os

import pytest_asyncio
from unittest.mock import patch
from httpx import ASGITransport, AsyncClient

from backend.models.entry import EntryCreate
from backend.models.journal import JournalCreate
from backend.models.workspace import WorkspaceCreate

os.environ.setdefault("JWT_SECRET", "test-secret-key")
os.environ.setdefault("JWT_ALGORITHM", "HS256")
os.environ.setdefault("JWT_EXPIRE_DAYS", "7")
TEST_DB_NAME = os.getenv("TEST_DB_NAME", "codexj-test")
import backend.constants

backend.constants.SQLITE_DB_URL = f"sqlite:///{TEST_DB_NAME}.db"
from backend.database.querying import (
    delete_journal_by_id,
    delete_workspace_by_id,
)
from backend.database.querying import engine as querying_engine
from backend.database.querying import (
    get_journals_by_workspace_id,
    get_user_by_username,
)
from backend.database.structural import (
    Session,
    UserModel,
)
from backend.database.structural import engine as structural_engine
from backend.database.structural import (
    init_db,
)
from backend.main import app_factory
from backend.utils.music_media import wait_for_music_lookup_tasks
from backend.utils.webpage_media import wait_for_webpage_archive_tasks
from backend.type_defs import new_id
from backend.utils.auth import get_current_user, hash_secret, set_privileged_mode
from backend.utils.common import utcnow
from backend.utils.data_management import (
    derive_dump_key,
    recursive_delete_entry,
    recursive_delete_journal,
    recursive_delete_user,
    recursive_delete_workspace,
)

# Known test credentials so roundtrip export/import tests can derive the correct dump key.
FIXTURE_HASHKEY = "fixture_hashkey_123"
FIXTURE_USERNAME = "test-user"
FIXTURE_DUMP_KEY = derive_dump_key(FIXTURE_HASHKEY, FIXTURE_USERNAME)
set_privileged_mode(False)
app = app_factory()
alternate_app = app_factory()


def _ensure_fixture_user() -> UserModel:
    user = get_user_by_username(FIXTURE_USERNAME)
    if user is not None:
        return user

    with Session() as session:
        user = UserModel(
            username=FIXTURE_USERNAME,
            password_hash=hash_secret("fixture_password_123"),
            hashkey_hash=hash_secret(FIXTURE_HASHKEY),
            dump_key=FIXTURE_DUMP_KEY,
            theme="light",
            created_at=utcnow(),
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        return user


def _ensure_alternate_fixture_user() -> UserModel:
    user = get_user_by_username("alternate-user")
    if user is not None:
        return user

    with Session() as session:
        user = UserModel(
            username="alternate-user",
            password_hash=hash_secret("fixture_password_123"),
            hashkey_hash=hash_secret(FIXTURE_HASHKEY),
            dump_key=FIXTURE_DUMP_KEY,
            theme="light",
            created_at=utcnow(),
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        return user


@pytest_asyncio.fixture
async def client():
    app.dependency_overrides[get_current_user] = _ensure_fixture_user

    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://localhost") as c:
        yield c

    await wait_for_webpage_archive_tasks()
    await wait_for_music_lookup_tasks()
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def alternate_user_client():
    alternate_app.dependency_overrides[get_current_user] = (
        _ensure_alternate_fixture_user
    )

    transport = ASGITransport(app=alternate_app)

    async with AsyncClient(transport=transport, base_url="http://alternate") as c:
        yield c

    await wait_for_webpage_archive_tasks()
    await wait_for_music_lookup_tasks()
    alternate_app.dependency_overrides.clear()


@pytest_asyncio.fixture()
async def make_workspace(client):
    ws_payload = WorkspaceCreate(name="Test Workspace").model_dump()
    ws_res = await client.post("/workspaces", json=ws_payload)
    assert ws_res.status_code == 201
    assert ws_res.json()["id"] is not None
    workspace_id = ws_res.json()["id"]
    yield workspace_id
    await recursive_delete_workspace(workspace_id, hard=True)


@pytest_asyncio.fixture()
async def make_alternate_workspace(client):
    ws_payload = WorkspaceCreate(name="Alternate Workspace").model_dump()
    ws_res = await client.post("/workspaces", json=ws_payload)
    assert ws_res.status_code == 201
    assert ws_res.json()["id"] is not None
    workspace_id = ws_res.json()["id"]
    yield workspace_id
    await recursive_delete_workspace(workspace_id, hard=True)


@pytest_asyncio.fixture
async def make_journal(client, make_workspace):
    workspace_id = make_workspace
    journal_payload = JournalCreate(name="Test Journal", description="").model_dump()
    journal_res = await client.post(
        f"/workspaces/{workspace_id}/journals", json=journal_payload
    )
    assert journal_res.status_code == 201
    assert journal_res.json()["id"] is not None
    journal_id = journal_res.json()["id"]
    yield journal_id
    await recursive_delete_journal(journal_id, hard=True)


@pytest_asyncio.fixture
async def make_alternate_journal(client, make_workspace):
    workspace_id = make_workspace
    journal_payload = JournalCreate(
        name="Alternate Journal", description=""
    ).model_dump()
    journal_res = await client.post(
        f"/workspaces/{workspace_id}/journals", json=journal_payload
    )
    assert journal_res.status_code == 201
    assert journal_res.json()["id"] is not None
    journal_id = journal_res.json()["id"]
    yield journal_id
    await recursive_delete_journal(journal_id, hard=True)


@pytest_asyncio.fixture
async def make_entry(client, make_journal):
    journal_id = make_journal
    entry_payload = EntryCreate(
        name="Test Entry",
        body={"ops": [{"insert": "Test content\n"}]},
        tags=["test"],
    ).model_dump()
    entry_res = await client.post(f"/journals/{journal_id}/entries", json=entry_payload)
    assert entry_res.status_code == 201
    assert entry_res.json()["id"] is not None
    entry_id = entry_res.json()["id"]
    yield entry_id
    await recursive_delete_entry(entry_id, hard=True)


TEST_CLIENT_ID = "test-client"
_save_revs = itertools.count(1)


async def save_entry(client, url: str, *, json=None, content=None, headers=None):
    """Edit an entry the way the editor does, in one call: check out, autosave
    the given fields into the draft, commit. Stands in for the old
    `PATCH /entries/{id}`; returns the first failing response, else the
    commit response (the committed entry). `headers` is accepted and ignored."""
    entry_id = url.rstrip("/").rsplit("/", 1)[-1]
    payload = json_module.loads(content) if content is not None else dict(json or {})
    checkout = await client.post(
        f"/entries/{entry_id}/checkout", json={"client_id": TEST_CLIENT_ID}
    )
    if checkout.status_code != 200:
        return checkout
    draft = await client.put(
        f"/entries/{entry_id}/draft",
        json={**payload, "client_id": TEST_CLIENT_ID, "rev": next(_save_revs)},
    )
    commit = await client.post(
        f"/entries/{entry_id}/commit", json={"client_id": TEST_CLIENT_ID}
    )
    return draft if draft.status_code != 200 else commit


@pytest_asyncio.fixture
async def make_invalid_id():
    """A well-formed id that doesn't belong to any record."""
    yield new_id()


@pytest_asyncio.fixture
async def enable_privileged_mode():
    set_privileged_mode(True)
    yield
    set_privileged_mode(False)


@pytest_asyncio.fixture(autouse=True)
async def stub_music_lookup():
    """Keep tests off the network; individual tests patch identify_song as needed."""
    with patch("backend.utils.music_lookup.identify_song", return_value=None):
        yield


@pytest_asyncio.fixture(scope="session", autouse=True)
async def manage_test_db():
    # SQLite-based tests use the shared local database file.
    init_db()

    yield
    # Release pooled connections first; Windows can't delete an open file.
    structural_engine.dispose()
    querying_engine.dispose()
    # The sqlite URL is relative to the working directory, so use the engine's path.
    db_file = os.path.abspath(structural_engine.url.database)
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(db_file + suffix):
            os.remove(db_file + suffix)


####
####
####
####
####
####
