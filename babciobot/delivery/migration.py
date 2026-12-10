"""Handle a group that Telegram migrated to a supergroup: record, log, fail."""

from __future__ import annotations

import logging
from typing import NoReturn

from babciobot.delivery.models import GroupChatIdStore, GroupMigrated

LOG = logging.getLogger(__name__)


def handle_group_migration(
    exc: GroupMigrated,
    *,
    group_chat_id: int,
    runtime_config: GroupChatIdStore | None,
) -> NoReturn:
    """Persist the new group id when possible, log it loudly, and re-raise clearly.

    The runtime ``config`` table is written for later reference, but the human must still
    update ``[chats] group`` in ``config.toml`` — that is what the next run reads.
    """
    new_chat_id = exc.new_chat_id
    recorded_note = "Recorded group_chat_id in the config table."
    if runtime_config is not None:
        try:
            runtime_config.set_group_chat_id(new_chat_id)
        except Exception:  # noqa: BLE001 - the send already failed; log and continue
            LOG.exception(
                "group migrated to %s but writing group_chat_id to the config table failed",
                new_chat_id,
            )
            recorded_note = "Could not record group_chat_id in the config table."
    else:
        recorded_note = "No runtime config store was injected."
    LOG.error(
        "group chat migrated: %s is now %s. %s Update [chats] group in config.toml "
        "to %s before the next run.",
        group_chat_id,
        new_chat_id,
        recorded_note,
        new_chat_id,
    )
    raise GroupMigrated(
        new_chat_id,
        f"group chat migrated from {group_chat_id} to {new_chat_id}; "
        f"update [chats] group in config.toml to {new_chat_id} and rerun",
    ) from exc
