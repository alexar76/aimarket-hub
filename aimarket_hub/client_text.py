"""The one sentence of an author-written refusal, for an HTTP or JSON-RPC answer.

Hub validators raise ``ValueError`` / ``PushConfigError`` / ``NotifyConfigError`` with a message
written for the caller ("returnImmediately must be a boolean"). That message is the answer. What must
never reach a client is the rest of an exception: a traceback, a chained cause, a repr. So the answer
is the first argument when it is a non-empty string, and the class name otherwise.
"""
from __future__ import annotations


def exc_text(exc: BaseException) -> str:
    first = exc.args[0] if exc.args else ""
    return first if isinstance(first, str) and first else type(exc).__name__
