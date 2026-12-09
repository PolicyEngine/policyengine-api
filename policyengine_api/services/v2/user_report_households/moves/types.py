"""Framework-independent data exchanged while household links move."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from uuid import UUID

    from policyengine_api.services.v2.user_report_households.types import (
        HouseholdContent,
        LinkedReport,
    )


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
    """One link and the household report it moves to.

    The new household report calculates ``household_id`` under ``report``'s
    baseline and reform policies and dynamics, and the ``variables`` the
    link's current run calculated (None: every variable). A None
    ``household_id`` stands for the new household's copy into the link's
    year, which the move stores first.
    """

    link: LinkState
    household_id: UUID | None
    report: LinkedReport
    variables: list[str] | None


@dataclass(frozen=True)
class ReportLinkMoves:
    """The links a user-report association's PATCH moves to the report it names.

    ``user_id`` owns the association and its links, and ``report_id`` is the
    report the association named when its links were read.
    ``user_household_ids`` are the links' user-household associations,
    sorted, which the write locks before the user-report association.
    """

    user_id: UUID
    user_report_id: UUID
    report_id: UUID | None
    user_household_ids: tuple[UUID, ...]
    moves: tuple[LinkMove, ...]


@dataclass(frozen=True)
class HouseholdLinkMoves:
    """The links a user-household association's PATCH moves to the household it names.

    ``user_id`` owns the association and its links. ``household_id`` is the
    household the association named when its links were read, and
    ``new_household_id`` the one the PATCH names. ``user_reports`` gives the
    report each of the links' user-report associations named then (None:
    only an API v1 report). ``copies`` are the new household's copies into
    the years of the links that need one, by year.
    """

    user_id: UUID
    user_household_id: UUID
    household_id: UUID | None
    new_household_id: UUID
    user_reports: Mapping[UUID, UUID | None]
    copies: Mapping[int, HouseholdContent]
    moves: tuple[LinkMove, ...]


@dataclass(frozen=True)
class MovedLink:
    """The household report and run created for a link to move to."""

    link_id: UUID
    report_id: UUID
    run_id: UUID
