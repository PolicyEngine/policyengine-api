"""Framework-independent data exchanged by the v2 published-report layers.

A published report is a saved report its author published as a public
page. The page has a summary, authors, tags and content of its own, and
shows one succeeded run of the saved report's report: each run it has
shown is a version, named by its run, and the newest is the one it shows.
Its author chooses its slug, the last part of its address. Authors are IDs
from the website's ``authors.json`` and tags the website's topic and
location tags. A slug, an author and a tag are each lower-case words joined
by hyphens, checked for form only. The content is an ordered list of
Markdown blocks and output-card blocks; a card is named by a key app v3
defines, has the width, caption and side text its author gave it, and is
removed when it is left out. A card may show one of the saved report's
households, by its household report and one of that report's runs, and a
chart of the run, by the calculations it draws. The page's card image may
have a credit, one line of plain text, and its author may show the image only
on the research page's card, not at the top of the page.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Literal, NamedTuple, Protocol

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from policyengine_api.data.v2.models.published_reports import (
    MAXIMUM_PUBLISHED_IMAGE_CREDIT_LENGTH,
    MAXIMUM_PUBLISHED_SUMMARY_LENGTH,
    PublishedImageMediaType,
)
from policyengine_api.query_parameters import (
    HYPHENATED_WORDS_PATTERN,
    PublishedSlug,
    ResourceId,
)
from policyengine_api.services.v2.household_calculations.types import (
    ListedVariableName,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from uuid import UUID

    from policyengine_api.data.v2.models import SimulationStatus
    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead
    from policyengine_api.services.v2.user_reports.types import (
        SharedBaselineReformRead,
        StoredJSONObject,
    )

MAXIMUM_PUBLISHED_AUTHORS = 10
MAXIMUM_PUBLISHED_TAGS = 20
MAXIMUM_CONTENT_BLOCKS = 100
MAXIMUM_MARKDOWN_LENGTH = 20_000
MAXIMUM_CAPTION_LENGTH = 500
MAXIMUM_NAME_LENGTH = 64
# The longest name a page may give a household: a user-household association's.
MAXIMUM_HOUSEHOLD_NAME_LENGTH = 255

# An author or tag ID as the website writes them, such as ``nikhil-woodruff``.
WebsiteId = Annotated[
    str,
    StringConstraints(pattern=HYPHENATED_WORDS_PATTERN, max_length=MAXIMUM_NAME_LENGTH),
]
# An output card's key as app v3 names it, such as ``budgetary_impact``.
OutputKey = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=MAXIMUM_NAME_LENGTH),
]


def _without_nul(text: str) -> str:
    """Refuse a NUL character (U+0000), which PostgreSQL can't store in text."""
    if "\x00" in text:
        msg = "Text can't hold a NUL character (U+0000)"
        raise ValueError(msg)
    return text


def _on_one_line(text: str) -> str:
    """Refuse a line break of any kind: a caption or a credit is one line."""
    if text.splitlines() != [text]:
        msg = "This text is one line, so it can't hold a line break"
        raise ValueError(msg)
    return text


def _not_blank(text: str) -> str:
    """Refuse text of only blanks, which would show as nothing."""
    if not text.strip():
        msg = "Text can't be only blanks"
        raise ValueError(msg)
    return text


PublishedSummary = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAXIMUM_PUBLISHED_SUMMARY_LENGTH),
    AfterValidator(_without_nul),
]
# A card image's credit: one line of plain text, checked as a card's caption is.
PublishedImageCredit = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAXIMUM_PUBLISHED_IMAGE_CREDIT_LENGTH),
    AfterValidator(_without_nul),
    AfterValidator(_on_one_line),
    AfterValidator(_not_blank),
]
AuthorIds = Annotated[
    list[WebsiteId], Field(min_length=1, max_length=MAXIMUM_PUBLISHED_AUTHORS)
]
Tags = Annotated[list[WebsiteId], Field(max_length=MAXIMUM_PUBLISHED_TAGS)]


class StrictPublicationModel(BaseModel):
    """Reject fields outside the published-report contract."""

    model_config = ConfigDict(extra="forbid")


class MarkdownBlock(StrictPublicationModel):
    """A section of Markdown the author wrote, rendered without raw HTML."""

    type: Literal["markdown"]
    markdown: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAXIMUM_MARKDOWN_LENGTH),
        AfterValidator(_without_nul),
    ]


class CardHousehold(StrictPublicationModel):
    """The household a card shows, by its household report and that report's run.

    ``report_id`` is the household report, ``run_id`` the run of it whose
    results the card shows, and ``name`` what the page calls the household.
    """

    report_id: ResourceId
    run_id: ResourceId
    name: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAXIMUM_HOUSEHOLD_NAME_LENGTH),
        AfterValidator(_without_nul),
        AfterValidator(_not_blank),
    ]


class SideCalculations(StrictPublicationModel):
    """A household run's extra calculation of each side.

    ``reform`` is None for a household report without a reform.
    """

    baseline: ResourceId
    reform: ResourceId | None = None


class CardChart(StrictPublicationModel):
    """A chart of one variable of a household's run, by the calculations it draws.

    ``across_earnings`` varies the head's employment income, and
    ``at_own_earnings`` is at the household's own earnings, or None. Each is
    an extra calculation API v2 stores (``household_run_calculations``). A
    write checks only that the first have axes and the second none, not which
    input varies or that both sides' axes are the same.
    """

    variable: Annotated[ListedVariableName, AfterValidator(_without_nul)]
    across_earnings: SideCalculations
    at_own_earnings: SideCalculations | None = None


class OutputBlock(StrictPublicationModel):
    """One of the report's output cards, named by app v3's key, and its layout.

    ``width`` is ``full``, the width of the page's text, or ``half``, with
    the Markdown ``side_text`` beside the card: a half-width card always has
    some, so no page shows half a row empty, and a full-width one never does.
    ``caption`` is a line of Markdown below the card, or None.

    ``household`` is the household the card shows, or None for a card of the
    published report itself. ``chart`` is the chart it draws of the
    household's run, or, on a published household report's page, of the
    page's own run; None for a card that draws none.
    """

    type: Literal["output"]
    output: OutputKey
    width: Literal["full", "half"] = "full"
    caption: (
        Annotated[
            str,
            StringConstraints(min_length=1, max_length=MAXIMUM_CAPTION_LENGTH),
            AfterValidator(_without_nul),
            AfterValidator(_on_one_line),
            AfterValidator(_not_blank),
        ]
        | None
    ) = None
    side_text: (
        Annotated[
            str,
            StringConstraints(min_length=1, max_length=MAXIMUM_MARKDOWN_LENGTH),
            AfterValidator(_without_nul),
            AfterValidator(_not_blank),
        ]
        | None
    ) = None
    household: CardHousehold | None = None
    chart: CardChart | None = None

    @model_validator(mode="after")
    def _side_text_beside_half_width(self) -> OutputBlock:
        if self.width == "half" and self.side_text is None:
            msg = "A half-width card needs side_text, the text beside it"
            raise ValueError(msg)
        if self.width == "full" and self.side_text is not None:
            msg = "A full-width card has no side_text; send width half with it"
            raise ValueError(msg)
        return self


ContentBlock = Annotated[MarkdownBlock | OutputBlock, Field(discriminator="type")]
Content = Annotated[list[ContentBlock], Field(max_length=MAXIMUM_CONTENT_BLOCKS)]


class VersionCard(StrictPublicationModel):
    """The household run and the chart one card showed in an earlier version.

    ``household_report_id`` and ``household_run_id`` are None for a chart of
    a published household report's own run.
    """

    output: OutputKey
    household_report_id: ResourceId | None = None
    household_run_id: ResourceId | None = None
    chart: CardChart | None = None


class CardIdentity(NamedTuple):
    """What makes a card the same card: its key, household report and variable.

    ``household_report_id`` is None for a card without a household, and
    ``variable`` for one without a chart.
    """

    output: str
    household_report_id: UUID | None
    variable: str | None

    def __str__(self) -> str:
        """Name the card as a refusal does."""
        name = self.output
        if self.household_report_id is not None:
            name += f" of household report {self.household_report_id}"
        if self.variable is not None:
            name += f" with a chart of {self.variable}"
        return name


def card_identity(card: OutputBlock | VersionCard) -> CardIdentity:
    """Return what makes a card the same as another, on a page or in a version."""
    if isinstance(card, VersionCard):
        household_report_id = card.household_report_id
    else:
        household_report_id = (
            None if card.household is None else card.household.report_id
        )
    return CardIdentity(
        output=card.output,
        household_report_id=household_report_id,
        variable=None if card.chart is None else card.chart.variable,
    )


def _duplicates(values: Sequence[str]) -> list[str]:
    """Return the values that appear more than once, in first-seen order."""
    seen: set[str] = set()
    repeated: list[str] = []
    for value in values:
        if value in seen and value not in repeated:
            repeated.append(value)
        seen.add(value)
    return repeated


def require_distinct(
    *,
    author_ids: list[str] | None,
    tags: list[str] | None,
    content: list[MarkdownBlock | OutputBlock] | None,
) -> None:
    """Raise ValueError when an author, a tag or an output card repeats.

    A card may repeat for another household, and a chart for another
    variable (``card_identity``).
    """
    cards = [
        str(card_identity(block))
        for block in content or []
        if isinstance(block, OutputBlock)
    ]
    for label, values in (
        ("author_ids", author_ids or []),
        ("tags", tags or []),
        ("output cards", cards),
    ):
        repeated = _duplicates(values)
        if repeated:
            msg = f"{label} may name each at most once; repeated: {repeated}"
            raise ValueError(msg)


class PublicationFields(StrictPublicationModel):
    """What a published report shows beside its run, and its slug.

    ``image_credit`` credits the page's card image, or is None for none.
    ``hide_header_image`` shows the card image only on the research page's
    card, not at the top of the page.
    """

    slug: PublishedSlug
    summary: PublishedSummary
    author_ids: AuthorIds
    tags: Tags = Field(default_factory=list)
    content: Content = Field(default_factory=list)
    show_past_versions: StrictBool = False
    image_credit: PublishedImageCredit | None = None
    hide_header_image: StrictBool = False

    @model_validator(mode="after")
    def _distinct(self) -> PublicationFields:
        require_distinct(
            author_ids=self.author_ids, tags=self.tags, content=self.content
        )
        return self


class PublicationCreateInput(PublicationFields):
    """A publication of a saved report: its fields and the run it shows.

    ``run_id`` is one of the report's runs: a report run of an economy or
    household report, or a budget-window run of a budget window.
    """

    run_id: ResourceId


# The one field an edit may send as null: null removes the card image's credit.
# Every other field has a value a page must have.
FIELDS_AN_EDIT_MAY_CLEAR = frozenset({"image_credit"})


def _without_default(field: dict[str, Any]) -> dict[str, Any]:
    """Return a field's schema without its default: left out, it stays as it is."""
    return {key: value for key, value in field.items() if key != "default"}


def _without_null(field: dict[str, Any]) -> dict[str, Any]:
    """Return a field's schema without the null and default ``| None`` gives it."""
    shown = _without_default(field)
    alternatives = [
        alternative
        for alternative in shown.pop("anyOf", [])
        if alternative != {"type": "null"}
    ]
    if len(alternatives) == 1:
        shown.update(alternatives[0])
    elif alternatives:
        shown["anyOf"] = alternatives
    return shown


def _edit_schema(schema: dict[str, Any]) -> None:
    """Show an edit's schema as the edit is checked.

    An edit sends at least one field, and may leave a field out but never
    send it as null, so each field shows its type alone, without the null
    alternative and null default its ``| None`` gives. A field an edit may
    clear keeps its null alternative. No field shows a default: one left out
    stays as it is.
    """
    schema["minProperties"] = 1
    for name, field in schema.get("properties", {}).items():
        schema["properties"][name] = (
            _without_default(field)
            if name in FIELDS_AN_EDIT_MAY_CLEAR
            else _without_null(field)
        )


def _version_schema(schema: dict[str, Any]) -> None:
    """Show a new version's schema as it is checked: its content is never null."""
    schema["properties"]["content"] = _without_null(schema["properties"]["content"])


class PublicationUpdateInput(StrictPublicationModel):
    """The fields of a published report an edit sends; the others stay.

    An edit sends at least one of them, and none as null but ``image_credit``,
    which null removes.
    """

    model_config = ConfigDict(extra="forbid", json_schema_extra=_edit_schema)

    slug: PublishedSlug | None = None
    summary: PublishedSummary | None = None
    author_ids: AuthorIds | None = None
    tags: Tags | None = None
    content: Content | None = None
    show_past_versions: StrictBool | None = None
    image_credit: PublishedImageCredit | None = None
    hide_header_image: StrictBool | None = None

    @model_validator(mode="after")
    def _checked(self) -> PublicationUpdateInput:
        if not self.model_fields_set:
            msg = "An edit sends at least one field"
            raise ValueError(msg)
        cleared = sorted(
            name
            for name in self.model_fields_set - FIELDS_AN_EDIT_MAY_CLEAR
            if getattr(self, name) is None
        )
        if cleared:
            msg = f"{', '.join(cleared)} cannot be null"
            raise ValueError(msg)
        require_distinct(
            author_ids=self.author_ids, tags=self.tags, content=self.content
        )
        return self


class PublicationVersionInput(StrictPublicationModel):
    """The run a published report moves to, as its new version, and its content.

    ``content`` replaces the page's content as the page moves, such as with
    each household's newer run. Left out, the page keeps the content it has.
    It is never null.
    """

    model_config = ConfigDict(extra="forbid", json_schema_extra=_version_schema)

    run_id: ResourceId
    content: Content | None = None

    @model_validator(mode="after")
    def _checked(self) -> PublicationVersionInput:
        if "content" in self.model_fields_set and self.content is None:
            msg = "content cannot be null"
            raise ValueError(msg)
        require_distinct(author_ids=None, tags=None, content=self.content)
        return self


@dataclass(frozen=True)
class PublishedRun:
    """The run a version shows: a report run or a budget-window run, never both."""

    report_run_id: UUID | None = None
    budget_window_run_id: UUID | None = None


@dataclass(frozen=True)
class ShownRun:
    """A run a published report shows or has shown, and when it moved to it.

    ``cards`` holds the household run and the chart each card of an earlier
    version showed; the version the page shows now has them in the page's
    content, and none here.
    """

    run_id: UUID
    published_at: datetime
    cards: tuple[VersionCard, ...] = ()


@dataclass(frozen=True)
class CardCalculationRow:
    """An extra calculation of a household's run, as a chart's checks read it.

    ``simulation_run_id`` is the side's run it calculates, ``variables`` what
    it calculates, and ``axes`` how it varies the household's inputs, or None
    for the household as entered. Its result isn't read.
    """

    simulation_run_id: UUID
    status: SimulationStatus
    variables: list[str]
    axes: list[Any] | None


@dataclass(frozen=True)
class PublicationVersionRead:
    """One run a published report has shown, with the versions it ran on.

    ``run_id`` is a report run's or a budget-window run's ID, and names the
    version: a page shows each run at most once. A budget-window run recorded
    before its versions were has none. ``published_at`` is when the page
    moved to the run.
    """

    run_id: UUID
    country_package_version: str | None
    policyengine_version: str | None
    published_at: datetime


@dataclass(frozen=True)
class PublishedImageUpload:
    """A card image as its author sends it: the declared media type and the bytes.

    ``declared_media_type`` is the request's ``Content-Type``, None when it
    sent none; the bytes decide the image's type, and it must agree.
    """

    declared_media_type: str | None
    data: bytes


@dataclass(frozen=True)
class PublishedImageSummaryRow:
    """A card image's type and SHA-256 as the database holds them, without its bytes."""

    media_type: str
    sha256: str


@dataclass(frozen=True)
class PublishedImageRow:
    """A card image's type, SHA-256 and bytes as the database holds them."""

    media_type: str
    sha256: str
    data: bytes


@dataclass(frozen=True)
class PublishedImageSummary:
    """A published report's card image as its reads name it: its type and SHA-256.

    ``sha256`` is the SHA-256 of the image's bytes in lower-case hexadecimal,
    the image's ETag.
    """

    media_type: PublishedImageMediaType
    sha256: str


@dataclass(frozen=True)
class PublishedImageRead:
    """A published report's card image as its author stored it.

    ``size_bytes`` is the image's size, and ``updated_at`` when it was
    stored, which is also when its page last changed.
    """

    media_type: PublishedImageMediaType
    sha256: str
    size_bytes: int
    updated_at: datetime


@dataclass(frozen=True)
class PublishedImageFile:
    """A published report's card image as anyone reads it, with its bytes."""

    media_type: PublishedImageMediaType
    sha256: str
    data: bytes


@dataclass(frozen=True)
class PublicationRead:
    """A published report as its owner reads it, with every version, newest first.

    ``slug`` is its current one, the last part of its address.
    ``published_at`` is when it was first published, and ``updated_at`` when
    any of it last changed, its card image included. ``image`` names the
    card image, or is None when the page has none. ``image_credit`` credits
    the card image, or is None; ``hide_header_image`` says whether the image
    shows only on the research page's card.
    """

    user_report_id: UUID
    slug: str
    country_id: str
    summary: str
    author_ids: list[str]
    tags: list[str]
    content: list[MarkdownBlock | OutputBlock]
    show_past_versions: bool
    versions: tuple[PublicationVersionRead, ...]
    published_at: datetime
    updated_at: datetime
    image: PublishedImageSummary | None
    image_credit: str | None
    hide_header_image: bool


@dataclass(frozen=True)
class ShownVersions:
    """The version a reader reads, and the versions a reader may open, newest first.

    ``content`` is the version read's: the page's, with that version's own
    household runs and charts.
    """

    version: PublicationVersionRead
    content: list[MarkdownBlock | OutputBlock]
    readable: tuple[PublicationVersionRead, ...]


@dataclass(frozen=True)
class PublishedSavedReportRead:
    """The saved report's presentation a published report shows.

    The same as a shared report's, without its owner, its owner's notes or
    its owner's saved-reform IDs; the reform it was compared with is named.
    ``archived`` says whether its owner took the saved report out of their
    lists in app v3.
    """

    source_note: str | None
    validation: StoredJSONObject | None
    budget_window_years: int | None
    baseline_reform: SharedBaselineReformRead | None
    archived: bool


@dataclass(frozen=True)
class PublishedReportRead:
    """A published report as anyone reads it.

    ``id`` is the saved report's ID, ``slug`` the page's current slug, the last part of
    its address, and ``title`` the saved report's name. ``version`` is the version read,
    and ``report`` the report with that version's run, labelled with the title.
    ``versions`` lists the versions a reader may open, newest first: every version while
    the author shows past versions, else only the newest. ``image`` names the page's
    card image, or is None when it has none; ``image_credit`` credits it, or is None,
    and ``hide_header_image`` says whether it shows only on the research page's card.
    """

    id: UUID
    slug: str
    country_id: str
    title: str | None
    summary: str
    author_ids: list[str]
    tags: list[str]
    content: list[MarkdownBlock | OutputBlock]
    show_past_versions: bool
    saved_report: PublishedSavedReportRead
    version: PublicationVersionRead
    versions: tuple[PublicationVersionRead, ...]
    published_at: datetime
    updated_at: datetime
    report: StoredReportRead
    image: PublishedImageSummary | None
    image_credit: str | None
    hide_header_image: bool


@dataclass(frozen=True)
class PublishedReportCardRow:
    """A published report's listing card as the database holds it.

    ``slug`` is the page's current one, ``title`` the saved report's name,
    ``report_data_last_modified`` when the page moved to the run it shows,
    and ``image_media_type`` and ``image_sha256`` the card image's, both None
    without one.
    """

    user_report_id: UUID
    slug: str
    title: str | None
    summary: str
    author_ids: list[str]
    tags: list[str]
    report_data_last_modified: datetime
    image_media_type: str | None
    image_sha256: str | None


@dataclass(frozen=True)
class PublishedReportCardRead:
    """A published report as the research page's listing shows it, as a card.

    ``id`` is the saved report's ID, ``slug`` the page's current slug, the
    last part of its address, and ``title`` the saved report's name.
    ``report_data_last_modified`` is when the page last moved to a newer run:
    an edit of the page's text or card image doesn't change it. ``image``
    names the card image, or is None when the page has none. Nothing of the
    owner's is in it.
    """

    id: UUID
    slug: str
    country_id: str
    title: str | None
    summary: str
    author_ids: list[str]
    tags: list[str]
    report_data_last_modified: datetime
    image: PublishedImageSummary | None


@dataclass(frozen=True)
class PublishedReportPage:
    """One page of a country's listing, newest report data first.

    ``has_more`` says whether more cards follow.
    """

    items: tuple[PublishedReportCardRead, ...]
    offset: int
    limit: int
    has_more: bool


class PublishedReportReader(Protocol):
    """Read a report with one of its runs, as ``GET /v2/reports/{id}`` does."""

    def get_report(
        self,
        *,
        country_id: str,
        report_id: UUID,
        run_id: UUID | None = None,
        requester: AccountPrincipal | None = None,
    ) -> StoredReportRead:
        """Return the country's report with its run ``run_id``."""
        ...
