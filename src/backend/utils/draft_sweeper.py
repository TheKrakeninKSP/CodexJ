"""Commit entry drafts that have gone quiet.

An editor commits its draft on Done, on leaving the page and on tab close, but
the last of those is best-effort (the browser may drop the request) and a
window left open in the background never leaves. So the app commits - and
releases the checkout of - any draft with no autosave for DRAFT_IDLE_SECONDS.
An editor still open on such an entry just checks it out again on its next
save. Runs once at startup (drafts left over from the last run) and then
every DRAFT_SWEEP_INTERVAL_SECONDS while the app is up.
"""

import asyncio
import sys
from datetime import timedelta

from backend.database.querying import commit_stale_entry_drafts
from backend.utils.common import utcnow

DRAFT_IDLE_SECONDS = 5 * 60
DRAFT_SWEEP_INTERVAL_SECONDS = 60


def sweep_idle_drafts() -> int:
    """Commit every draft idle for DRAFT_IDLE_SECONDS; returns how many."""
    return commit_stale_entry_drafts(utcnow() - timedelta(seconds=DRAFT_IDLE_SECONDS))


async def run_draft_sweeper() -> None:
    """Sweep forever (until cancelled), off the event loop thread."""
    while True:
        try:
            await asyncio.to_thread(sweep_idle_drafts)
        except Exception as exc:  # keep sweeping; one bad pass shouldn't stop it
            sys.stderr.write(f"Draft sweep failed: {exc}\n")
        await asyncio.sleep(DRAFT_SWEEP_INTERVAL_SECONDS)
