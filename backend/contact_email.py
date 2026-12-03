"""Which contact e-mail identifies SourceVerifier to Crossref, OpenAlex and others.

The address can come from the environment (``.env``) or from the settings
page. A value saved in the settings wins, because it is the later, explicit
choice and must survive a restart; removing it falls back to the environment
value. The effective address is kept in ``REFCHECKER_CONTACT_EMAIL``, which
every checker reads when a check starts.
"""

import os
from typing import Optional, Tuple

VARIABLE = "REFCHECKER_CONTACT_EMAIL"
_environment_value: Optional[str] = None
_captured = False


def capture_environment() -> Optional[str]:
    """Remember the address the process was started with (once)."""
    global _environment_value, _captured
    if not _captured:
        _environment_value = (os.environ.get(VARIABLE) or "").strip() or None
        _captured = True
    return _environment_value


def describe(stored: Optional[str]) -> Tuple[str, str]:
    """The effective address and where it comes from: database or environment."""
    # Capture first: applying a saved address overwrites the variable, and the
    # environment value must be the one the process started with.
    from_environment = capture_environment()
    stored = (stored or "").strip()
    if stored:
        return stored, "database"
    return from_environment or "", "environment" if from_environment else "database"


def apply(stored: Optional[str]) -> Tuple[str, str]:
    """Make the effective address the one the next check uses."""
    email, storage = describe(stored)
    if email:
        os.environ[VARIABLE] = email
    else:
        os.environ.pop(VARIABLE, None)
    return email, storage
