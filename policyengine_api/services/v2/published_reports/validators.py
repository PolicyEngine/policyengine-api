"""Checks and typed errors for publishing saved reports and reading them publicly.

The owner's errors extend the saved-item errors the user routes answer: not
found is 404 and a conflict with stored state 409. The public reads' are their
own. A card image is a PNG, JPEG or WebP image of at most 1 MiB, recognised by
its first bytes, which must agree with the media type its upload declares.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from policyengine_api.data.v2.models import ReportRunStatus, SimulationStatus
from policyengine_api.data.v2.models.published_reports import (
    MAXIMUM_PUBLISHED_IMAGE_BYTES,
    PublishedImageMediaType,
)
from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationNotFoundError,
)
from policyengine_api.services.v2.user_reports.validators import is_blank_name

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        PublishedReport,
        Report,
        ReportRun,
        UserReportAssociation,
    )
    from policyengine_api.services.v2.published_reports.types import (
        CardCalculationRow,
        CardChart,
        PublicationVersionRead,
        PublishedImageSummary,
        PublishedImageUpload,
        ShownRun,
    )

# A card image as a read returns it: its type and SHA-256, or with its bytes.
ImageT = TypeVar("ImageT")

# The first bytes of each card image type: a PNG's eight-byte signature, a
# JPEG's start-of-image marker and the first byte of its next marker, and a
# WebP's RIFF container, whose form type follows its four-byte size.
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"
_RIFF_SIGNATURE = b"RIFF"
_WEBP_FORM_TYPE = b"WEBP"


class PublicationNotFoundError(AssociationNotFoundError):
    """The owner's saved report is not published (404)."""


class PublicationExistsError(AssociationConflictError):
    """The saved report is already published (409)."""


class PublicationSlugTakenError(AssociationConflictError):
    """Another published report has the slug, or had it before (409)."""


class UnpublishableUserReportError(AssociationConflictError):
    """The saved report names no detailed-save report, or has no name (409)."""


class PublicationRunNotFoundError(AssociationNotFoundError):
    """The run is not one of the saved report's report's runs (404)."""


class PublicationRunNotSucceededError(AssociationConflictError):
    """The run has not succeeded, so it has no results to show (409)."""


class PublicationRunAlreadyShownError(AssociationConflictError):
    """The published report has shown the run already (409)."""


class PublicationHouseholdNotFoundError(AssociationNotFoundError):
    """A card's household is neither on the saved report nor on its page (404)."""


class PublicationCalculationNotFoundError(AssociationNotFoundError):
    """A chart's calculation isn't of its household's run (404)."""


class PublicationCalculationUnusableError(AssociationConflictError):
    """A chart's calculation can't be drawn as the chart names it (409)."""


class PublicationChartHouseholdMissingError(AssociationConflictError):
    """A chart on a society-wide report's page names no household (409)."""


class PublishedReportNotFoundError(LookupError):
    """No published report has this ID in this country (404)."""


class PublishedVersionNotFoundError(LookupError):
    """The published report has no version with this run that readers may open (404)."""


class PublicationImageNotFoundError(AssociationNotFoundError):
    """The owner's published report has no card image to remove (404)."""


class PublishedImageNotFoundError(LookupError):
    """No published report has this ID in this country with a card image (404)."""


class UnsupportedPublishedImageError(ValueError):
    """The card image isn't a PNG, JPEG or WebP image of the type declared (415)."""


class PublishedImageTooLargeError(ValueError):
    """The card image is larger than 1 MiB (413)."""


class PublishedReportStorageError(RuntimeError):
    """The database could not be read for a published report (503)."""


def require_publishable(association: UserReportAssociation) -> UUID:
    """Return the detailed-save report a saved report names, if it can be published.

    Raise UnpublishableUserReportError for a saved report that names only a
    v1 report output, or has no name, the page's title, or only blanks.
    """
    if association.report_id is None:
        msg = (
            f"Saved report {association.id} names only a v1 report output; "
            "only a saved report of a detailed-save report can be published"
        )
        raise UnpublishableUserReportError(msg)
    if is_blank_name(association.name):
        msg = (
            f"Saved report {association.id} has no name, which its published "
            "page shows as its title; name it first"
        )
        raise UnpublishableUserReportError(msg)
    return association.report_id


def require_unpublished(
    publication: PublishedReport | None, *, user_report_id: UUID
) -> None:
    """Raise PublicationExistsError when the saved report is published."""
    if publication is not None:
        msg = (
            f"Saved report {user_report_id} is already published; edit it, or "
            "move it to another run as a new version"
        )
        raise PublicationExistsError(msg)


def require_free_slug(
    slug_owner_id: UUID | None, *, user_report_id: UUID, slug: str
) -> None:
    """Raise PublicationSlugTakenError when another published report has the slug.

    ``slug_owner_id`` is the ID of the published report that has the slug or
    had it before, None when there is none. A page may take back one of its
    own earlier slugs.
    """
    if slug_owner_id is not None and slug_owner_id != user_report_id:
        msg = f"Another published report has the slug {slug}"
        raise PublicationSlugTakenError(msg)


def require_publication(
    publication: PublishedReport | None, *, user_report_id: UUID
) -> PublishedReport:
    """Return the saved report's publication, or raise PublicationNotFoundError."""
    if publication is None:
        msg = f"Saved report {user_report_id} is not published"
        raise PublicationNotFoundError(msg)
    return publication


def require_report_row(report: Report | None, *, report_id: UUID) -> Report:
    """Return the saved report's report, or raise PublicationRunNotFoundError.

    A saved report's foreign key keeps its report, so this is never None
    unless the database was changed by hand.
    """
    if report is None:
        msg = f"Report {report_id} was not found, so it has no runs"
        raise PublicationRunNotFoundError(msg)
    return report


def require_succeeded_run(
    status: ReportRunStatus | None, *, report_id: UUID, run_id: UUID
) -> None:
    """Check a run's status, read from the report's own runs.

    Raise PublicationRunNotFoundError when the report has no such run (None),
    and PublicationRunNotSucceededError unless it has succeeded.
    """
    if status is None:
        msg = f"Report {report_id} has no run {run_id}"
        raise PublicationRunNotFoundError(msg)
    if status is not ReportRunStatus.SUCCEEDED:
        msg = (
            f"Run {run_id} is {status.value}; only a succeeded run, which has "
            "results, can be published"
        )
        raise PublicationRunNotSucceededError(msg)


def require_household_on_report(
    report_id: UUID, *, household_report_ids: Collection[UUID]
) -> None:
    """Raise PublicationHouseholdNotFoundError unless a card may show the household.

    ``household_report_ids`` are the household reports of the saved report's
    households now, and those the page's stored content names.
    """
    if report_id not in household_report_ids:
        msg = f"Household report {report_id} isn't on this saved report"
        raise PublicationHouseholdNotFoundError(msg)


def require_household_report_page(report: Report) -> None:
    """Raise PublicationChartHouseholdMissingError unless it is a household report.

    A chart without a household is of the page's own run, and only a
    household report's run has calculations to draw.
    """
    if report.type != "household":
        msg = "A chart on this page must name its household"
        raise PublicationChartHouseholdMissingError(msg)


def _require_calculation(
    calculation_id: UUID,
    calculations: Mapping[UUID, CardCalculationRow],
    *,
    run_id: UUID,
    simulation_run_id: UUID | None,
    side: str,
) -> CardCalculationRow:
    """Return a stored calculation of one side of the run, or raise not found."""
    calculation = calculations.get(calculation_id)
    if calculation is None or calculation.simulation_run_id != simulation_run_id:
        msg = f"Run {run_id} has no calculation {calculation_id} for its {side}"
        raise PublicationCalculationNotFoundError(msg)
    return calculation


def _unusable_reason(
    calculation: CardCalculationRow, *, variable: str, across_earnings: bool
) -> str | None:
    """Return why a chart can't draw the calculation, or None when it can.

    An empty list of axes varies nothing, but the simulation service answers
    lists of values for it, so it is neither across earnings nor at the
    household's own.
    """
    if calculation.status is not SimulationStatus.SUCCEEDED:
        return f"it is {calculation.status.value}, and only a succeeded one has results"
    if variable not in calculation.variables:
        return f"it doesn't calculate {variable}"
    if across_earnings and not calculation.axes:
        return "it isn't across earnings"
    if calculation.axes is not None and not across_earnings:
        return "it has axes, so it isn't at the household's own earnings"
    return None


def require_chart_calculations(
    chart: CardChart,
    run: ReportRun,
    calculations: Mapping[UUID, CardCalculationRow],
) -> None:
    """Check that a chart draws succeeded calculations of the household's run.

    ``calculations`` are the stored ones the chart may name, by ID. Raise
    PublicationCalculationNotFoundError for one that isn't of the run's side
    it is named for, such as a reform's when the run has no reform, and
    PublicationCalculationUnusableError for one that hasn't succeeded, lacks
    the chart's variable, or has no axis where the chart is across earnings,
    or has axes where it shows the household's own, and for a chart that
    leaves out the reform of a run that has one.
    """
    for sides, across_earnings in (
        (chart.across_earnings, True),
        (chart.at_own_earnings, False),
    ):
        if sides is None:
            continue
        for side, calculation_id, simulation_run_id in (
            ("baseline", sides.baseline, run.baseline_simulation_run_id),
            ("reform", sides.reform, run.reform_simulation_run_id),
        ):
            if calculation_id is None:
                if simulation_run_id is None:
                    continue
                msg = (
                    f"Calculation {sides.baseline} can't be shown: run {run.id} "
                    "has a reform, and the chart names no calculation of its reform"
                )
                raise PublicationCalculationUnusableError(msg)
            reason = _unusable_reason(
                _require_calculation(
                    calculation_id,
                    calculations,
                    run_id=run.id,
                    simulation_run_id=simulation_run_id,
                    side=side,
                ),
                variable=chart.variable,
                across_earnings=across_earnings,
            )
            if reason is not None:
                msg = f"Calculation {calculation_id} can't be shown: {reason}"
                raise PublicationCalculationUnusableError(msg)


def require_new_run(shown_runs: Sequence[ShownRun], *, run_id: UUID) -> None:
    """Raise PublicationRunAlreadyShownError when the page shows or showed the run."""
    if any(shown.run_id == run_id for shown in shown_runs):
        msg = f"The published report has shown run {run_id} already"
        raise PublicationRunAlreadyShownError(msg)


def require_published_report(
    found: tuple[PublishedReport, UserReportAssociation] | None,
    *,
    user_report_id: UUID,
    country_id: str,
) -> tuple[PublishedReport, UserReportAssociation]:
    """Return a published report and its saved report, or raise not found."""
    if found is None:
        msg = f"No published report {user_report_id} in {country_id}"
        raise PublishedReportNotFoundError(msg)
    return found


def readable_versions(
    versions: Sequence[PublicationVersionRead], *, show_past_versions: bool
) -> tuple[PublicationVersionRead, ...]:
    """Return the versions a reader may open, newest first.

    That is every version while the author shows past versions, else the
    newest alone. ``versions`` is newest first, and never empty.
    """
    return tuple(versions) if show_past_versions else (versions[0],)


def require_readable_version(
    readable: Sequence[PublicationVersionRead], *, run_id: UUID | None
) -> PublicationVersionRead:
    """Return the version to read: the one with the run ``run_id``, else the newest.

    Raise PublishedVersionNotFoundError when no version a reader may open
    has that run.
    """
    if run_id is None:
        return readable[0]
    for version in readable:
        if version.run_id == run_id:
            return version
    msg = f"The published report has no version with run {run_id} that readers may open"
    raise PublishedVersionNotFoundError(msg)


def image_media_type(data: bytes) -> PublishedImageMediaType | None:
    """Return the card image type ``data``'s first bytes show, or None.

    PNG, JPEG and WebP are the only types; anything else, SVG among them,
    is None.
    """
    if data.startswith(_PNG_SIGNATURE):
        return "image/png"
    if data.startswith(_JPEG_SIGNATURE):
        return "image/jpeg"
    if data.startswith(_RIFF_SIGNATURE) and data[8:12] == _WEBP_FORM_TYPE:
        return "image/webp"
    return None


def declared_media_type(content_type: str | None) -> str | None:
    """Return a Content-Type's media type in lower case, without its parameters."""
    if content_type is None:
        return None
    return content_type.split(";", 1)[0].strip().lower() or None


def require_card_image(image: PublishedImageUpload) -> PublishedImageMediaType:
    """Return an uploaded card image's media type, as its first bytes show it.

    Raise PublishedImageTooLargeError above 1 MiB, and
    UnsupportedPublishedImageError unless it is a PNG, JPEG or WebP image
    whose type the upload's Content-Type declares.
    """
    if len(image.data) > MAXIMUM_PUBLISHED_IMAGE_BYTES:
        msg = "A card image may be at most 1 MiB"
        raise PublishedImageTooLargeError(msg)
    media_type = image_media_type(image.data)
    if media_type is None:
        msg = "A card image must be a PNG, JPEG or WebP image"
        raise UnsupportedPublishedImageError(msg)
    if declared_media_type(image.declared_media_type) != media_type:
        msg = f"This card image is {media_type}; send it with Content-Type {media_type}"
        raise UnsupportedPublishedImageError(msg)
    return media_type


def require_publication_image(
    image: PublishedImageSummary | None, *, user_report_id: UUID
) -> PublishedImageSummary:
    """Return the published report's card image, or raise not found for its owner."""
    if image is None:
        msg = f"Published report {user_report_id} has no card image"
        raise PublicationImageNotFoundError(msg)
    return image


def require_published_image(
    image: ImageT | None, *, user_report_id: UUID, country_id: str
) -> ImageT:
    """Return a published report's card image, or raise not found for anyone."""
    if image is None:
        msg = f"No published report {user_report_id} in {country_id} has a card image"
        raise PublishedImageNotFoundError(msg)
    return image
