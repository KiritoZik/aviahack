import os
from pathlib import Path
from secrets import token_urlsafe
from tempfile import NamedTemporaryFile


def pilot_token() -> str | None:
    configured = os.environ.get("ARCTICFLOW_PILOT_TOKEN", "").strip()
    if configured:
        return configured
    location = os.environ.get("ARCTICFLOW_PILOT_TOKEN_FILE")
    if not location:
        return None
    try:
        return Path(location).read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None


def initialize() -> None:
    location = os.environ.get("ARCTICFLOW_PILOT_TOKEN_FILE")
    if not location or pilot_token() is not None:
        return
    target = Path(location)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent) as pending:
        pending.write(token_urlsafe(32) + "\n")
        pending.flush()
        try:
            os.link(pending.name, target)
        except FileExistsError:
            if pilot_token() is None:
                raise RuntimeError("The local pilot credential file is empty") from None


if __name__ == "__main__":
    initialize()
