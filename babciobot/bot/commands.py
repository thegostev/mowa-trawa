"""The Telegram command menu: the four visible learner commands (LAG-1440).

The menu is what Telegram shows in the ``/`` autocomplete. The hidden ``/zart`` easter egg
(formerly ``/chuj``) is wired as a handler but deliberately kept out of this list.
Descriptions are Ukrainian, the default coach language, matching ``/pomoc``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from telegram import BotCommand


@dataclass(frozen=True)
class MenuEntry:
    """One learner command as shown in the Telegram command menu."""

    command: str
    description: str


#: The visible learner commands, in the order Telegram shows them.
MENU: tuple[MenuEntry, ...] = (
    MenuEntry("dalej", "Наступний елемент"),
    MenuEntry("zglos", "Повідомити, що моя польська неправильна"),
    MenuEntry("koniec", "Закрити відкриту розмову"),
    MenuEntry("pomoc", "Показати список команд"),
)


class MenuBot(Protocol):
    """The one Telegram method :func:`register_menu` needs."""

    async def set_my_commands(self, commands: Sequence[BotCommand]) -> None:
        """Publish the bot's command menu."""
        ...


def menu_commands() -> list[BotCommand]:
    """Return the menu entries as Telegram ``BotCommand`` objects."""
    return [BotCommand(entry.command, entry.description) for entry in MENU]


async def register_menu(bot: MenuBot) -> None:
    """Publish the four-command learner menu to Telegram."""
    await bot.set_my_commands(menu_commands())


__all__ = ["MENU", "MenuBot", "MenuEntry", "menu_commands", "register_menu"]
