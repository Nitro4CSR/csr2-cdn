"""Typed decoders for the crew-invite player name search (`crews/searchPlayer`).

Kept in its own module rather than ``service_models`` so that scalar wire keys
such as ``avatar_index``, ``preferred_avatar_type`` and ``last_log_in_time``
have a single typed reader there (see ``crew_optional_data``); these results are
a different entity (a searched player, not a crew member) that merely shares
some field names.

Server behaviour is live-verified (0.7.6): a page holds at most 50 results and
only two pages exist (``page_offset`` 0 and 1, which overlap), so one search
term reaches roughly 50..100 distinct players, not the whole playerbase.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Tuple

from csr2cdn.service_models import _payload, _int, _optional_str, ServiceResponseError


@dataclass(frozen=True)
class PlayerSearchResult:
    """One `crews/searchPlayer` result row (the crew-invite name search).

    These are the public profile fields the in-game invite screen shows for a
    matched player. `facebook_id` is deliberately NOT promoted to a typed
    attribute (a real-world social account, like elsewhere in this package); it
    stays reachable in `extras` along with any other unrecognised wire keys.
    """
    player_uid: str = field(repr=False)
    name: str
    crew_uid: Optional[str] = None
    level: Optional[int] = None
    tier: Optional[int] = None
    player_rp: Optional[int] = None
    garage_value: Optional[int] = None
    career_earning: Optional[int] = None
    car_pp: Optional[int] = None
    car_ep: Optional[int] = None
    last_log_in_time: Optional[int] = None
    avatar_index: Optional[int] = None
    preferred_avatar_type: Optional[str] = None
    #: Whether the authenticated account has already invited this player.
    invited: Optional[bool] = None
    extras: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_wire(cls, raw: Mapping[str, Any]) -> "PlayerSearchResult":
        if not isinstance(raw, Mapping):
            raise ServiceResponseError("player-search row must be an object")
        player_uid = raw.get("player_uid")
        name = raw.get("name")
        if not isinstance(player_uid, str) or not 0 < len(player_uid.strip()) <= 180:
            raise ServiceResponseError("player-search player_uid missing or malformed")
        if not isinstance(name, str) or len(name) > 512:
            raise ServiceResponseError("player-search name missing or malformed")
        invited = raw.get("invited")
        return cls(
            player_uid=player_uid, name=name,
            crew_uid=_optional_str(raw, "crew_uid"),
            level=_int(raw, "level"), tier=_int(raw, "tier"),
            player_rp=_int(raw, "player_rp"),
            garage_value=_int(raw, "garage_value"),
            career_earning=_int(raw, "career_earning"),
            car_pp=_int(raw, "car_pp"), car_ep=_int(raw, "car_ep"),
            last_log_in_time=_int(raw, "last_log_in_time"),
            avatar_index=_int(raw, "avatar_index"),
            preferred_avatar_type=_optional_str(raw, "preferred_avatar_type"),
            invited=invited if isinstance(invited, bool) else None,
            extras=dict(raw))


@dataclass(frozen=True)
class PlayerSearchResults:
    """`crews/searchPlayer` response: a page of matched players.

    The server caps a page at 50 results and exposes only two pages
    (`page_offset` 0 and 1), so a single term reaches roughly 50..100 distinct
    players, not the whole playerbase. `page_size` / `page_offset` as echoed by
    the server stay available in `extras`.
    """
    players: Tuple[PlayerSearchResult, ...]
    extras: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_response(cls, response: Any) -> "PlayerSearchResults":
        node = _payload(response)
        rows = node.get("results")
        if not isinstance(rows, list) or len(rows) > 10000:
            raise ServiceResponseError("player-search results array missing or invalid")
        parsed = tuple(PlayerSearchResult.from_wire(row) for row in rows)
        return cls(parsed, dict(node))

    @property
    def page_size(self) -> Optional[int]:
        return _int(self.extras, "page_size")

    @property
    def page_offset(self) -> Optional[int]:
        return _int(self.extras, "page_offset")
