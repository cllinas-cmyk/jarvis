"""Logins you choose to save, kept in the Mac's Keychain: the encrypted store Safari and Wi-Fi passwords use.

They're only ever typed into the site they belong to (see Browser.log_in). They never go to Claude, the screen or the log.
"""
import json

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "Jarvis"


def save(host: str, user: str, password: str) -> None:
    try:
        keyring.set_password(SERVICE, host, json.dumps([user, password]))
    except KeyringError as e:
        raise ValueError("The Mac's Keychain didn't let me save that login.") from e


def get(host: str) -> tuple[str, str] | None:
    try:
        saved = keyring.get_password(SERVICE, host)
    except KeyringError as e:
        print(f"[logins] {type(e).__name__}")
        return None
    return tuple(json.loads(saved)) if saved else None


def forget(host: str) -> None:
    try:
        keyring.delete_password(SERVICE, host)
    except PasswordDeleteError:
        pass  # there wasn't one
    except KeyringError as e:
        raise ValueError("The Keychain didn't let me remove that login. You can delete it in the Keychain Access app.") from e
