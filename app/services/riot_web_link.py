"""The rule that links Riot web series to VLR matches: pure functions, no I/O.

Measured on 114 days (562 of 614 Riot series linked, with no same-team same-day collisions): an
equal unordered normalised name pair plus a two-hour start-time window, then a six-hour window only
when exactly one candidate remains. A series with one team still to be decided links on its decided
team, so an upcoming final links before its other side is known. Ambiguity is never guessed at; an
unlinked series simply stays VLR-only.
"""

import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app import schemas
from app.constants import (
    RIOT_WEB_LINK_FALLBACK_WINDOW,
    RIOT_WEB_LINK_WINDOW,
    RIOT_WEB_NAME_SUFFIXES,
    RIOT_WEB_TEAM_ALIASES,
    TBD,
)
from app.schemas.riot_web import NamePair

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RiotCandidate:
    """A Riot series and what linking it to VLR needs."""

    riot_id: str
    start_time: datetime
    teams: tuple[str, str]
    league_name: str


@dataclass(frozen=True)
class Link:
    """A Riot series and the one VLR match it is."""

    riot_id: str
    vlr_match_id: str
    vlr_event_id: str | None
    minutes: int


def normalise(name: str, game_changers: bool) -> str:
    """Fold a team name to its comparison key.

    The ``GC`` roster marker is dropped before the generic suffixes, so "Barça eSports GC" meets
    Riot's "Barça eSports"; outside a Game Changers competition it is kept, because VLR fields
    both "MIBR" and "MIBR GC".

    :param name: Team display name.
    :param game_changers: Whether the competition is a Game Changers event.
    :return: Lowercase ASCII words, without a trailing generic suffix.
    """
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    tokens = re.sub(r"[^a-z0-9]+", " ", folded).split()
    if game_changers:
        tokens = [token for token in tokens if token != "gc"]
    while tokens and tokens[-1] in RIOT_WEB_NAME_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def is_game_changers(competition: str) -> bool:
    """Detect a Game Changers competition from either side's name for it.

    VLR calls it the event and Riot the league, so one substring rule keeps both readings
    comparable; a different rule per side would let a GC roster meet its main-roster fixture.

    :param competition: VLR event name or Riot league name.
    :return: True when the name marks a Game Changers competition.
    """
    return "game changers" in competition.casefold()


def _alias_index(game_changers: bool) -> dict[str, frozenset[str]]:
    """Normalise the alias table for one GC reading.

    Keeping both readings in one index leaks a GC roster's alias to the main roster: Riot's
    ``Made In Brazil`` would meet VLR's ``MIBR`` outside a Game Changers competition.

    :param game_changers: Whether the competition is a Game Changers event.
    :return: Riot key to VLR keys, both normalised under the same reading.
    """
    index: dict[str, set[str]] = {}
    for riot_name, vlr_names in RIOT_WEB_TEAM_ALIASES.items():
        key = normalise(riot_name, game_changers)
        for vlr_name in vlr_names:
            value = normalise(vlr_name, game_changers)
            if key and value and key != value:
                index.setdefault(key, set()).add(value)
    return {key: frozenset(values) for key, values in index.items()}


_ALIASES = {game_changers: _alias_index(game_changers) for game_changers in (False, True)}


def team_keys(name: str, game_changers: bool, *, riot: bool) -> frozenset[str]:
    """List every key a team name may be known by.

    :param name: Team display name.
    :param game_changers: Whether the competition is a Game Changers event.
    :param riot: Whether the name is Riot's, so its alias table applies.
    :return: The normalised name and, for Riot, its VLR aliases.
    """
    key = normalise(name, game_changers)
    aliases = _ALIASES[game_changers].get(key, frozenset()) if riot else frozenset()
    return frozenset(filter(None, {key} | aliases))


def _side_keys(name: str, game_changers: bool, *, riot: bool) -> frozenset[str] | None:
    """List a series side's keys: empty for a team still to be decided.

    :param name: Team display name.
    :param game_changers: Whether the competition is a Game Changers event.
    :param riot: Whether the name is Riot's.
    :return: The keys, an empty set for TBD, or None for a name that folds to nothing.
    """
    if _is_tbd(name):
        return frozenset()
    return team_keys(name, game_changers, riot=riot) or None


def _is_tbd(name: str) -> bool:
    """Check whether a team name is a to-be-decided placeholder.

    :param name: Team name from either source.
    :return: Whether the name is VLR's or Riot's TBD.
    """
    return name.casefold() == TBD


def link(riot: Sequence[RiotCandidate], vlr: Sequence[schemas.Match], claimed: set[str]) -> list[Link]:
    """Link each Riot series to the one VLR match it is, never guessing.

    Uniqueness is judged against every VLR match with the same name pair, including already claimed
    ones: a claimed match outside the time window would otherwise make a time-shifted match look
    unique. A claim is skipped, not swapped for a different fit.

    :param riot: Riot series, usually the unlinked rows whose start time is near now.
    :param vlr: Cached VLR listing; its ``time`` is UTC, unlike the site's ``data-utc-ts``.
    :param claimed: VLR match IDs already linked in the database.
    :return: One link per unambiguously matched Riot series. A series with no candidate, several
        candidates, or a claim already taken is left unlinked.
    """
    entries = []
    for match in {match.id: match for match in vlr}.values():
        game_changers = is_game_changers(match.event)
        first = _side_keys(match.team1.name, game_changers, riot=False)
        second = _side_keys(match.team2.name, game_changers, riot=False)
        if first is not None and second is not None and (first or second):
            entries.append((match, NamePair(first=first, second=second), game_changers))

    links = []
    taken = set(claimed)
    tier1_pairs = 0
    # The nearest VLR offset of each name pair; a wrong TIMEZONE shifts them all by about the same amount.
    offsets = []
    for candidate in sorted(riot, key=lambda series: series.start_time):
        game_changers = is_game_changers(candidate.league_name)
        first = _side_keys(candidate.teams[0], game_changers, riot=True)
        second = _side_keys(candidate.teams[1], game_changers, riot=True)
        if first is None or second is None or not (first or second):
            continue
        pair = NamePair(first=first, second=second)
        candidates = [
            match
            for match, other, other_game_changers in entries
            if other_game_changers == game_changers and pair.matches(other)
        ]
        if not candidates:
            continue
        offsets.append(min((match.time - candidate.start_time for match in candidates), key=abs))
        within_two_hours = [
            match for match in candidates if abs(match.time - candidate.start_time) <= RIOT_WEB_LINK_WINDOW
        ]
        if within_two_hours:
            tier1_pairs += 1
            if len(within_two_hours) != 1:
                logger.warning(
                    "Riot series %s fits %d VLR matches inside %s; linking none",
                    candidate.riot_id,
                    len(within_two_hours),
                    RIOT_WEB_LINK_WINDOW,
                )
                continue
            chosen = within_two_hours[0]
        else:
            within_six_hours = [
                match for match in candidates if abs(match.time - candidate.start_time) <= RIOT_WEB_LINK_FALLBACK_WINDOW
            ]
            if len(candidates) != 1 or len(within_six_hours) != 1:
                if within_six_hours:
                    logger.warning(
                        "Riot series %s fits %d VLR matches inside %s; linking none",
                        candidate.riot_id,
                        len(within_six_hours),
                        RIOT_WEB_LINK_FALLBACK_WINDOW,
                    )
                continue
            chosen = within_six_hours[0]
        if chosen.id in taken:
            logger.info(
                "Riot series %s fits VLR %s, which is already linked; not linking", candidate.riot_id, chosen.id
            )
            continue
        taken.add(chosen.id)
        delta = chosen.time - candidate.start_time
        links.append(
            Link(
                riot_id=candidate.riot_id,
                vlr_match_id=chosen.id,
                vlr_event_id=chosen.event_id,
                minutes=round(delta.total_seconds() / 60),
            )
        )

    # Rematches miss the window at scattered offsets; three that agree within the window point at the clock.
    offsets.sort()
    if not tier1_pairs and any(later - earlier <= RIOT_WEB_LINK_WINDOW for earlier, later in zip(offsets, offsets[2:])):
        logger.error("Riot and VLR times disagree for every name match; check TIMEZONE against the host zone")
    return links
