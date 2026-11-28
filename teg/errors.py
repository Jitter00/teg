"""Errors teg reports to the user (CLI) or the model (MCP server)."""

import difflib


class TegError(Exception):
    """An expected failure with a message that explains what to do about it."""


def not_found(kind, name, candidates):
    """TegError for a missing object, with a "did you mean" hint when a name is close."""
    message = f"{kind} '{name}' not found"
    close = difflib.get_close_matches(name, list(candidates), n=3, cutoff=0.6)
    if close:
        message += f"; did you mean {', '.join(repr(c) for c in close)}?"
    return TegError(message)
