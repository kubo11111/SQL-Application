"""Remembers recent connections. Passwords go to the system keychain only."""

from __future__ import annotations

import json
from dataclasses import asdict, replace

import keyring
from keyring.errors import KeyringError, PasswordDeleteError
from PySide6.QtCore import QSettings

from .db import ConnectionSettings

SERVICE = "SQL Application"
_KEY = "connections"
_LIMIT = 10


def load_connections() -> list[ConnectionSettings]:
    """Saved connections, most recent first, without passwords."""
    try:
        saved = json.loads(str(QSettings().value(_KEY, "[]")))
        return [ConnectionSettings(**item) for item in saved]
    except (ValueError, TypeError):
        return []


def save_connection(settings: ConnectionSettings) -> None:
    others = [c for c in load_connections() if c.label != settings.label]
    _store([settings, *others][:_LIMIT])


def forget_connection(settings: ConnectionSettings) -> None:
    _store([c for c in load_connections() if c.label != settings.label])
    delete_password(settings)


def _store(connections: list[ConnectionSettings]) -> None:
    items = [asdict(replace(c, password="")) for c in connections]
    for item in items:
        del item["password"]
    QSettings().setValue(_KEY, json.dumps(items))


def load_password(settings: ConnectionSettings) -> str | None:
    try:
        return keyring.get_password(SERVICE, settings.label)
    except KeyringError:
        return None


def save_password(settings: ConnectionSettings) -> bool:
    """False if this computer has no usable keychain."""
    try:
        keyring.set_password(SERVICE, settings.label, settings.password)
        return True
    except KeyringError:
        return False


def delete_password(settings: ConnectionSettings) -> None:
    try:
        keyring.delete_password(SERVICE, settings.label)
    except (PasswordDeleteError, KeyringError):
        pass
