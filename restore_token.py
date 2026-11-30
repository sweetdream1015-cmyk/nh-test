"""Restore the newest NH access token from cache or an nhplug-token artifact.

An issue_comment run cannot save the Actions cache, so a token minted
during a comment would be lost and the next run would mint again. That
second mint revokes the token the other job is using. This keeps the
copy whose saved_at is newer. Prints OK cache, OK restore, or OK none.
Does not print the token.
"""

import os

import restore_ladder_state as restore

_PATH = os.environ.get("NHPLUG_TOKEN_PATH", ".nhplug-token/token.json")
_NAME = "nhplug-token"
_FILE = "token.json"
_WORKFLOWS = (
    "ladder-intraday.yml",
    "ladder-reset.yml",
    "ladder-cancel-dup.yml",
    "ladder-adjust.yml",
    "soxl-rebuild.yml",
    "tqqq-exception.yml",
)


def main():
    path = os.environ.get("NHPLUG_TOKEN_PATH", _PATH)
    old = (restore._PATH, restore._NAME, restore._WORKFLOWS, restore._ARTIFACT_FILE)
    restore._PATH = path
    restore._NAME = _NAME
    restore._WORKFLOWS = _WORKFLOWS
    restore._ARTIFACT_FILE = _FILE
    try:
        return restore.main()
    finally:
        (
            restore._PATH,
            restore._NAME,
            restore._WORKFLOWS,
            restore._ARTIFACT_FILE,
        ) = old


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        print("OK none")
        raise SystemExit(0)
