"""Offers that are paid only at the seller's own door, and which match a program takes first.

Some peers (agent-exec.448c.org, mach402.dev) sell each tool at its own URL over x402 and have no
invoke route. This hub neither sells such an offer nor can give a newcomer a free call of it: the
first answer is the seller's 402, payable from the buyer's own wallet. Search did not say so, and a
program that takes the first match met a refusal ("current weather in Berlin", 31 December 2026).

The rule changes the first place only, and only between matches that fit the request alike. It asks how
an offer is paid, never whose it is, and nothing is removed.
"""

from __future__ import annotations

from typing import Any

#: How far below the leader another match may score and still count as fitting the request alike.
CLOSE_MATCH = 0.03


def paid_at_door(capability: Any) -> bool:
    """A priced offer the peer sells at the tool's own URL (`Capability.peer_endpoint`)."""
    try:
        price = float(getattr(capability, "price_per_call_usd", 0) or 0)
    except (TypeError, ValueError):
        return False
    return price > 0 and bool(str(getattr(capability, "peer_endpoint", "") or "").strip())


def callable_first(matches: list) -> list:
    """Put first the best match that can be called through this hub, when it fits as well as the leader.

    Only when the leader is paid at its seller's door. "As well" means a score within CLOSE_MATCH and
    the same words of the request found in the same places (the lexical score is not lower). Every
    other match keeps its order, so the leader becomes the second one.
    """
    if not matches or not paid_at_door(matches[0].capability):
        return matches
    leader = matches[0]
    for index, match in enumerate(matches):
        if leader.score - match.score > CLOSE_MATCH:
            break
        if not paid_at_door(match.capability) and match.lexical_score >= leader.lexical_score:
            return [match, *matches[:index], *matches[index + 1:]]
    return matches
