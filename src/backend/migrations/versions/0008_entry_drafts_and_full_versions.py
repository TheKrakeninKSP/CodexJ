"""Add entry_draft (autosave working copy + checkout) and full version snapshots.

Revision ID: 9c5e1a3f7b42
Revises: 8b4d0f2e6a31
Create Date: 2026-12-02

The editor now autosaves into a per-entry draft row that also records which
client has the entry checked out; committing copies the draft onto the entry
and records a version. Versions gain the remaining entry fields (name,
metadata, theme, date, timezone) so one can be replayed in full. Existing
versions keep NULL there, meaning "not recorded" - backfilling from the
current entry would be wrong for older versions.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "9c5e1a3f7b42"
down_revision: Union[str, None] = "8b4d0f2e6a31"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VERSION_COLUMNS = (
    ("name", sa.String()),
    ("custom_metadata", sa.Text()),
    ("theme", sa.Text()),
    ("date_created", sa.DateTime(timezone=True)),
    ("timezone", sa.String()),
)


def _columns(conn, table: str) -> set[str]:
    return {row[1] for row in conn.execute(sa.text(f"PRAGMA table_info('{table}')"))}


def upgrade() -> None:
    conn = op.get_bind()
    existing = _columns(conn, "entry_version")
    for name, type_ in _VERSION_COLUMNS:
        if name not in existing:
            op.add_column("entry_version", sa.Column(name, type_, nullable=True))

    if "entry_draft" not in sa.inspect(conn).get_table_names():
        op.create_table(
            "entry_draft",
            sa.Column("entry_id", sa.String(36), sa.ForeignKey("entry.id"), primary_key=True),
            sa.Column("tags", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("name", sa.String(), nullable=True),
            sa.Column("timezone", sa.String(), nullable=True),
            sa.Column("body", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("custom_metadata", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("theme", sa.Text(), nullable=True),
            sa.Column("media_refs", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("date_created", sa.DateTime(timezone=True), nullable=False),
            sa.Column("client_id", sa.String(64), nullable=False),
            sa.Column("client_label", sa.String(), nullable=True),
            sa.Column("rev", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("checked_out_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_saved_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    # Uncommitted drafts are lost on downgrade; commit them first if it matters.
    op.drop_table("entry_draft")
    with op.batch_alter_table("entry_version") as batch_op:
        for name, _ in reversed(_VERSION_COLUMNS):
            batch_op.drop_column(name)
