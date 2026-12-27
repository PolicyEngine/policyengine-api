"""Framework-independent data exchanged while household links move."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Mapping
    from uuid import UUID

    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdContent,
        LinkedReport,
    )


class HouseholdInYear(NamedTuple):
    """A household, and a year a link's household report calculates it in."""

    household_id: UUID
    year: int


@dataclass(frozen=True)
class LinkState:
    """A link row as the PATCH's first read found it.

    The PATCH moves the link only while its row still holds these values.
    """

    id: UUID
    user_report_id: UUID
    user_household_id: UUID
    year: int
    report_id: UUID
    current_run_id: UUID


@dataclass(frozen=True)
class LinkMove:
    """One link, the year it ends in and the household report it moves to.

    The new household report calculates ``household_id`` in ``year``, or its
    copy into that year when the move stores one, under ``report``'s
    baseline and reform policies and dynamics, and the ``variables`` the
    link's current run calculated (None: every variable).
    """

    link: LinkState
    year: int
    household_id: UUID
    report: LinkedReport
    variables: list[str] | None


@dataclass(frozen=True)
class ReportLinkMoves:
    """The links a user-report association's PATCH moves to the report it names.

    ``user_id`` owns the association and its links, and ``report_id`` is the
    report the association named when its links were read.
    ``user_household_ids`` are the links' user-household associations,
    sorted, which the write locks before the user-report association.
    ``copies`` are the copies to store of the households whose links end in
    another year, by household and year. ``dropped`` are the links the write
    deletes, because another link of the same user-household association
    ends in the year each would move to.
    """

    user_id: UUID
    user_report_id: UUID
    report_id: UUID | None
    user_household_ids: tuple[UUID, ...]
    copies: Mapping[HouseholdInYear, HouseholdContent]
    moves: tuple[LinkMove, ...]
    dropped: tuple[LinkState, ...]


@dataclass(frozen=True)
class HouseholdLinkMoves:
    """The links a user-household association's PATCH moves to the household it names.

    ``user_id`` owns the association and its links. ``household_id`` is the
    household the association named when its links were read, and
    ``new_household_id`` the one the PATCH names. ``user_reports`` gives the
    report each of the links' user-report associations named then (None:
    only an API v1 report). ``copies`` are the new household's copies into
    the years of the links that need one, by household and year.
    """

    user_id: UUID
    user_household_id: UUID
    household_id: UUID | None
    new_household_id: UUID
    user_reports: Mapping[UUID, UUID | None]
    copies: Mapping[HouseholdInYear, HouseholdContent]
    moves: tuple[LinkMove, ...]


@dataclass(frozen=True)
class MovedLink:
    """The year a link moves to, and the household report and run created for it."""

    link_id: UUID
    year: int
    report_id: UUID
    run_id: UUID
