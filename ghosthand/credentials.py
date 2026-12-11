"""The Anthropic API key, kept in the macOS Keychain rather than in a file or a shell profile.

A key in the environment (ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN) still wins, so scripts and CI work as
before. The key is read and written through the Security framework (keyring): it never appears on a command line.
"""

import os

import keyring
from keyring.errors import KeyringError

from .errors import GhosthandError

SERVICE = "Ghosthand"
ACCOUNT = "Anthropic API key"
ENVIRONMENT = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


class CredentialsError(GhosthandError):
    pass


def stored_key() -> str | None:
    try:
        return keyring.get_password(SERVICE, ACCOUNT) or None
    except KeyringError:
        return None


def key_source() -> str | None:
    """Where the agent's credentials come from: "environment", "keychain", or None."""
    if any(os.environ.get(name) for name in ENVIRONMENT):
        return "environment"
    if stored_key():
        return "keychain"
    return None


def keychain_key() -> str | None:
    """The Keychain's key, when the environment does not provide credentials of its own."""
    return None if key_source() == "environment" else stored_key()


def check_key(key: str) -> None:
    """Raises CredentialsError, with a reason a person can act on, unless the API accepts `key`."""
    import anthropic

    key = key.strip()
    if not key.startswith("sk-ant-"):
        raise CredentialsError("this is not an Anthropic API key: those start with sk-ant-")
    try:
        anthropic.Anthropic(api_key=key, max_retries=0, timeout=15).models.list(limit=1)
    except anthropic.AuthenticationError as error:
        raise CredentialsError("the Anthropic API refused this key: check it at console.anthropic.com") from error
    except anthropic.APIConnectionError as error:
        raise CredentialsError(f"cannot reach the Anthropic API to check the key: {error}") from error
    except anthropic.APIError as error:
        raise CredentialsError(f"the Anthropic API could not check the key: {error}") from error


def store_key(key: str) -> None:
    """Checks `key` with the API, then keeps it in the Keychain."""
    check_key(key)
    try:
        keyring.set_password(SERVICE, ACCOUNT, key.strip())
    except KeyringError as error:
        raise CredentialsError(f"the Keychain refused the key: {error}") from error


def forget_key() -> bool:
    """Removes the key from the Keychain; False if there was none."""
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
        return True
    except KeyringError:
        return False
