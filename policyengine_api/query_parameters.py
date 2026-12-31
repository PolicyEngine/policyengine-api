"""Canonical query-parameter definitions shared by HTTP frameworks."""

from __future__ import annotations

import json
from types import UnionType
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Literal,
    TypeVar,
    Union,
    get_args,
    get_origin,
)
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from policyengine_api.constants import LOCAL_AREA_BREAKDOWN_REGIONS
from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    validate_policyengine_version,
)
from policyengine_api.data.v2.models.published_reports import (
    MAXIMUM_PUBLISHED_SLUG_LENGTH,
)
from policyengine_api.services.economic_impact_request import LocalAreaBreakdown
from policyengine_api.services.v2.metadata.types import MetadataRegionType
from policyengine_api.services.v2.user_types.types import (
    MAXIMUM_EMAIL_SEARCH_MATCHES,
)
from policyengine_api.spm import SPMSelection
from policyengine_api.supported_countries import SupportedCountryId
from policyengine_api.utils.budget_window import (
    BUDGET_WINDOW_MAX_END_YEAR,
    BUDGET_WINDOW_MAX_YEARS,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

DEFAULT_QUERY_LIMIT = 100
# A report list reads every named report and the run its read answers in a few
# queries.
MAXIMUM_LISTED_REPORTS = 25
MAXIMUM_QUERY_LIMIT = 500
MAXIMUM_USER_ID_LENGTH = 255


def normalize_country_id(value: object) -> object:
    """Lowercase a textual country ID before its supported-value check."""
    return value.lower() if isinstance(value, str) else value


def validate_legacy_user_id(value: str) -> str:
    """Reject an empty or whitespace-only legacy user identifier."""
    if not value.strip():
        msg = "legacy user_id must contain at least one non-whitespace character"
        raise ValueError(msg)
    return value


CountryId = Annotated[
    SupportedCountryId,
    BeforeValidator(normalize_country_id),
    Field(description="Supported PolicyEngine country ID"),
]
PolicyEngineVersion = Annotated[
    str,
    Field(max_length=128, description="Canonical non-placeholder PEP 440 version"),
    AfterValidator(validate_policyengine_version),
]
Offset = Annotated[int, Field(ge=0, description="Zero-based result offset")]
Limit = Annotated[
    int,
    Field(
        ge=1,
        le=MAXIMUM_QUERY_LIMIT,
        description="Maximum number of returned resources",
    ),
]
ResourceId = Annotated[UUID, Field(description="Exact resource UUID")]
# Lower-case letters and digits in words joined by single hyphens, as the
# website writes its posts' names and its authors' and tags' IDs.
HYPHENATED_WORDS_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
# The last part of a published report's address, such as
# ``expanding-the-child-tax-credit``, which its author chooses.
PublishedSlug = Annotated[
    str,
    StringConstraints(
        pattern=HYPHENATED_WORDS_PATTERN, max_length=MAXIMUM_PUBLISHED_SLUG_LENGTH
    ),
]
# A report's dataset-independent key, as the simulation service stores it: the
# SHA-256 of its definition without the dataset, in lowercase hexadecimal.
DatasetIndependentKey = Annotated[
    str,
    Field(
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "A report's dataset_independent_key: 64 lowercase hexadecimal digits"
        ),
    ),
]
DefaultYear = Annotated[
    int,
    Field(
        ge=1900,
        le=2200,
        description="Default year for values without explicit period keys",
    ),
]
UserId = Annotated[
    UUID,
    Field(description="V2 user UUID; does not prove caller control"),
]
MAXIMUM_LEGACY_RESOURCE_ID = 2**63 - 1
LegacyResourceId = Annotated[
    int,
    Field(
        ge=1,
        le=MAXIMUM_LEGACY_RESOURCE_ID,
        description="Exact country-scoped v1 database identifier",
    ),
]
LegacyUserId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAXIMUM_USER_ID_LENGTH,
        description="Exact opaque v1 user identifier",
    ),
    AfterValidator(validate_legacy_user_id),
]


class StrictQueryParameters(BaseModel):
    """Base for query contracts that reject every undeclared field."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            msg = f"SPM field {name!r} must not be repeated"
            raise ValueError(msg)
        result[name] = value
    return result


def parse_spm_query_value(value: object) -> dict[str, object] | SPMSelection:
    """Decode a single JSON object, preserving omissions and rejecting duplicates."""
    if isinstance(value, str):
        value = json.loads(value, object_pairs_hook=_unique_json_object)
    if not isinstance(value, (dict, SPMSelection)):
        msg = "spm must be a JSON object"
        raise ValueError(msg)  # noqa: TRY004  # Pydantic reports ValueError as a validation error; TypeError would escape as a 500
    return value


def parse_integer_query_value(value: object) -> object:
    """Preserve integer-string parsing; decimal spellings such as 2.0 are invalid."""
    return int(value) if isinstance(value, str) else value


# The bounds come before the parsing, so the OpenAPI document names them.
BudgetWindowYearQueryValue = Annotated[
    int,
    Field(ge=1900, le=2200, description="A year of the report's budget window"),
    BeforeValidator(parse_integer_query_value),
]


EconomyRegion = Annotated[str, Field(min_length=1, description="Sub-national region")]
EconomyYear = Annotated[
    str, Field(pattern=r"^[0-9]{4}$", description="Four-digit calendar year")
]
SPMQuerySelection = Annotated[SPMSelection, BeforeValidator(parse_spm_query_value)]


class EconomyQuery(StrictQueryParameters):
    """Common legacy economy query options; identifiers remain in the path."""

    region: EconomyRegion
    version: str | None = Field(
        default=None,
        description="Country model version; omission uses the installed version",
    )
    spm: SPMQuerySelection | None = Field(
        default=None, description="A single JSON-encoded SPM selection object"
    )

    def calculation_options(self) -> dict[str, Any]:
        """Return only public computation options, with omissions preserved."""
        return {} if self.spm is None else {"spm": self.spm.model_dump(mode="json")}


class AnnualEconomyQuery(EconomyQuery):
    """Complete query contract for the annual economy route."""

    time_period: EconomyYear
    target: Literal["general", "cliff"] = "general"
    breakdown: LocalAreaBreakdown | None = Field(
        default=None,
        description=(
            "local_areas computes only the UK constituency and local-authority "
            "impacts, in a run separate from the national result. UK only, with "
            f"region one of: {', '.join(LOCAL_AREA_BREAKDOWN_REGIONS)}; "
            "not with target=cliff"
        ),
    )

    def calculation_options(self) -> dict[str, Any]:
        """Add ``breakdown`` only when requested, so other options hashes stay put."""
        options = super().calculation_options()
        if self.breakdown is not None:
            options["breakdown"] = self.breakdown
        return options


class BudgetWindowEconomyQuery(EconomyQuery):
    """Complete query contract for the budget-window economy route."""

    start_year: EconomyYear
    window_size: Annotated[int, BeforeValidator(parse_integer_query_value)] = Field(
        ge=1,
        le=BUDGET_WINDOW_MAX_YEARS,
        description=(
            "Number of years; start_year + window_size - 1 must not exceed 2099"
        ),
    )
    target: Literal["general"] = "general"

    @model_validator(mode="after")
    def validate_end_year(self) -> BudgetWindowEconomyQuery:
        """Reject a window whose last year falls after BUDGET_WINDOW_MAX_END_YEAR."""
        if int(self.start_year) + self.window_size - 1 > BUDGET_WINDOW_MAX_END_YEAR:
            msg = (
                "budget-window end_year must be "
                f"{BUDGET_WINDOW_MAX_END_YEAR} or earlier"
            )
            raise ValueError(msg)
        return self


class CountryQuery(StrictQueryParameters):
    """Required country selection shared by country-scoped routes."""

    country_id: CountryId


class CatalogQuery(CountryQuery):
    """Country plus an optional exact PolicyEngine.py catalog version."""

    policyengine_version: PolicyEngineVersion | None = None


ParameterSearchFileFormat = Literal[2]
"""The parameter search file format API v2 publishes and accepts in a request.

It must equal ``PARAMETER_SEARCH_FILE_FORMAT``; a ``Literal`` can't take a
variable, so a test ties the two. A client names this format in the address it
caches, and API v2 refuses any other, so a cached copy at that address is
always in this format. When API v2 publishes a new format, it must go on
answering a request that names this one, from this format's stored rows, until
app v3 sends the new one, because the app v3 deployed then still sends this
one. Widening this type alone is not enough: the search file read always reads
``PARAMETER_SEARCH_FILE_FORMAT``, so it must then read the format the request
names. Publication keeps a version's rows of an earlier format, because it only
inserts them; only pruning a version deletes its rows.
"""


class ParameterSearchFileQuery(CatalogQuery):
    """The parameter search file read: a catalog version and an optional format."""

    format: (
        Annotated[ParameterSearchFileFormat, BeforeValidator(parse_integer_query_value)]
        | None
    ) = Field(
        default=None,
        description=(
            "The search file format the client reads. API v2 refuses a format "
            "it doesn't publish, so a client can put the format in the address "
            "it caches"
        ),
    )


class PaginationQuery(StrictQueryParameters):
    """Canonical bounded offset/limit pagination."""

    offset: Offset = 0
    limit: Limit = DEFAULT_QUERY_LIMIT


class CountryListQuery(StrictQueryParameters):
    """Query contract for the countries list, which takes no parameters."""


class CatalogVersionQuery(StrictQueryParameters):
    """An optional exact catalog version, for routes with the country in the path."""

    policyengine_version: PolicyEngineVersion | None = None


class CatalogPageQuery(CatalogQuery, PaginationQuery):
    """Query contract for one page of a catalog's resources."""


class VariableCollectionQuery(CatalogPageQuery):
    """Query contract for a page of a catalog's variables."""

    search: str | None = Field(
        default=None,
        description="Case-insensitive substring of the name, label or description",
    )


class RegionCollectionQuery(CatalogPageQuery):
    """Query contract for a page of a catalog's regions."""

    region_type: MetadataRegionType | None = Field(
        default=None, description="Keep only regions of this type"
    )


class ParameterTreeLevelQuery(CatalogPageQuery):
    """Query contract shared by the routes that list one level of a parameter tree."""

    parent_path: str = Field(
        default="",
        max_length=512,
        description=(
            "Path of the node whose direct children are listed; empty for the "
            "top level. A bracket schedule's brackets are its children."
        ),
    )


class ParameterChildrenQuery(ParameterTreeLevelQuery):
    """Query contract for one level of a catalog version's parameter tree."""

    reform_changeable: bool = Field(
        default=False,
        description=(
            "List only the children a reform can change, sorted by label, with "
            "child counts that count only those"
        ),
    )


class DynamicParameterChildrenQuery(ParameterTreeLevelQuery):
    """Query contract for one level of a catalog version's dynamic parameter tree."""

    settable: bool = Field(
        default=False,
        description=(
            "List only the children a dynamic may set (a dynamic parameter "
            "whose economy or household flag is true, and every node above "
            "one), sorted by label, with child counts that count only those"
        ),
    )


MAXIMUM_PARAMETER_NAMES = 100
ParameterName = Annotated[
    str,
    Field(min_length=1, max_length=512, description="Exact parameter path"),
]


class CatalogParameterQuery(CatalogQuery):
    """Query contract for fetching several parameters of a catalog by name."""

    name: list[ParameterName] = Field(
        min_length=1,
        max_length=MAXIMUM_PARAMETER_NAMES,
        description="Exact parameter paths; repeat the key for each one",
    )


class ParameterCollectionQuery(CatalogPageQuery):
    """Query contract for a page of a catalog's parameters."""

    search: str | None = Field(
        default=None,
        description="Case-insensitive substring of the name, label or description",
    )
    name: list[ParameterName] | None = Field(
        default=None,
        max_length=MAXIMUM_PARAMETER_NAMES,
        description="Keep only these exact parameter paths; repeat the key",
    )


class ParameterValueCollectionQuery(CatalogPageQuery):
    """Query contract for a page of a catalog's current-law parameter values."""

    parameter_id: ResourceId | None = None
    parameter_name: list[ParameterName] | None = Field(
        default=None,
        max_length=MAXIMUM_PARAMETER_NAMES,
        description="Keep only these exact parameter paths' values; repeat the key",
    )
    current: bool = Field(
        default=False,
        description="Keep only the values in effect today (UTC)",
    )


class PolicyCreateQuery(CatalogQuery):
    """Query contract for native immutable policy creation."""


class PolicyDetailQuery(CountryQuery):
    """Query contract for country-scoped policy detail reads."""


class DynamicCreateQuery(CatalogQuery):
    """Query contract for native immutable dynamic creation."""


class DynamicDetailQuery(CountryQuery):
    """Query contract for country-scoped dynamic detail reads."""


class PolicyCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for an exact-filtered policy collection."""

    tax_benefit_model_id: ResourceId | None = None


class UserPolicyCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for the signed-in user's policy associations."""

    policy_id: ResourceId | None = None
    legacy_policy_id: LegacyResourceId | None = None


class UserDynamicCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for the current user's saved dynamics."""

    dynamic_id: ResourceId | None = None


EmailSearch = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=320),
    Field(
        description=(
            "Part of a user's email address, matched ignoring case. Text with "
            "< or > is refused (422), and so is text that more than "
            f"{MAXIMUM_EMAIL_SEARCH_MATCHES} Auth0 users match"
        )
    ),
]


class AdminUserCollectionQuery(PaginationQuery):
    """Query contract for admins' list of signed-in users, in every country."""

    email: EmailSearch | None = None


class AdminInvitationCollectionQuery(PaginationQuery):
    """Query contract for admins' list of open email invitations."""


class HouseholdCreateQuery(CountryQuery):
    """Query contract for native immutable household creation."""


class HouseholdDetailQuery(CountryQuery):
    """Query contract for country-scoped household detail reads."""


class UserHouseholdCreateQuery(CountryQuery):
    """Query contract for native user-household association creation."""


class UserHouseholdDetailQuery(CountryQuery):
    """Query contract for country-scoped association detail reads."""


class UserHouseholdCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for the signed-in user's household associations."""

    household_id: ResourceId | None = None
    legacy_household_id: LegacyResourceId | None = None


class UserHouseholdUpdateQuery(CountryQuery):
    """Query contract for country-scoped association updates."""


class UserHouseholdDeleteQuery(CountryQuery):
    """Query contract for country-scoped association deletion."""


class UserSimulationCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for the signed-in user's simulation associations."""

    legacy_simulation_id: LegacyResourceId | None = None


class UserReportCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for the signed-in user's report associations.

    ``user_household_id`` keeps only the associations that include that
    user-household association of the user's: those naming a household report
    of its household, and the society-wide ones it is linked to.
    """

    legacy_report_id: LegacyResourceId | None = None
    user_household_id: ResourceId | None = Field(
        default=None,
        description=(
            "Only the reports that include this user-household association: "
            "the household reports of its household, and the society-wide "
            "reports it is linked to"
        ),
    )


class ReportCreateQuery(CountryQuery):
    """Query contract for creating a report; the body names the same country."""


class ReportDetailQuery(CountryQuery):
    """Query contract for reading one report in a country.

    ``run_id`` names the run to read: a report run of an economy or household
    report, or a budget-window run of a budget window. Without it the report
    is read with the requesting user's newest recorded run, else its newest
    succeeded run that wasn't forced, else its newest run that wasn't forced.
    ``year`` reads one year of a budget window, as an economy report: that
    year's report run of the window run read.
    """

    run_id: ResourceId | None = Field(
        default=None,
        description=(
            "The report's run to read: one of its report runs, or a budget "
            "window's budget-window run. Without it, the requesting user's "
            "newest recorded run, else the newest succeeded run that wasn't "
            "forced, else the newest run that wasn't forced."
        ),
    )
    year: BudgetWindowYearQueryValue | None = Field(
        default=None,
        description=(
            "A year of a budget window to read as an economy report: that "
            "year's report run of the window run read, and its result. Only a "
            "budget window takes it."
        ),
    )


class PublishedReportCollectionQuery(CountryQuery, PaginationQuery):
    """Query contract for a page of a country's published reports, as cards.

    With ``slug``, the page holds the country's one published report that has
    or had it, or none.
    """

    slug: PublishedSlug | None = Field(
        default=None,
        description=(
            "Lists only the published report that has, or had, this slug, the "
            "last part of its address; none when there isn't one in the "
            "country. The card's own slug is its current one."
        ),
    )


class PublishedReportQuery(CountryQuery):
    """Query contract for reading a published report in a country.

    ``run_id`` names the version to read by the run it shows: the newest, or
    an earlier one while its author shows past versions. Without it, the
    newest is read.
    """

    run_id: ResourceId | None = Field(
        default=None,
        description=(
            "The run of the published report's version to read: its newest "
            "version's, or an earlier one's while its author shows past "
            "versions. Without it, the newest."
        ),
    )


class ReportRunsQuery(CountryQuery):
    """Query contract for a report's runs in a country: listing or starting one."""


class HouseholdRunCalculationQuery(CountryQuery):
    """Query contract for an extra calculation of one of a country's household runs."""


class ReportCollectionQuery(CountryQuery):
    """Query contract for listing chosen reports of a country, or finding them.

    Give either ``report_id``, repeated once per report and at most 25
    times, or one ``dataset_independent_key``, which finds the country's
    reports that share it; never both.
    """

    report_id: list[ResourceId] = Field(
        default_factory=list,
        max_length=MAXIMUM_LISTED_REPORTS,
        description=(
            "A report to list; repeat the key for each report. Not with "
            "dataset_independent_key"
        ),
    )
    dataset_independent_key: DatasetIndependentKey | None = Field(
        default=None,
        description=(
            "Find the country's reports with this dataset_independent_key, which "
            "a national report shares with its local-area report. Not with "
            "report_id"
        ),
    )

    @model_validator(mode="after")
    def require_one_filter(self) -> ReportCollectionQuery:
        """Refuse a query naming both report_id and a key, or neither."""
        if bool(self.report_id) == (self.dataset_independent_key is not None):
            msg = "Give either report_id or dataset_independent_key"
            raise ValueError(msg)
        return self


class SimulationCreateQuery(CountryQuery):
    """Query contract for creating a simulation; the body names the same country."""


class SimulationDetailQuery(CountryQuery):
    """Query contract for reading one simulation in a country."""


QueryParametersT = TypeVar("QueryParametersT", bound=StrictQueryParameters)


class DuplicateScalarQueryParameterError(ValueError):
    """Raised when a scalar query field is supplied more than once."""

    def __init__(self, parameter_name: str) -> None:
        """Record the public name of the repeated query parameter."""
        self.parameter_name = parameter_name
        super().__init__(
            f"scalar query parameter {parameter_name!r} must not be repeated"
        )


def _annotation_is_list(annotation: object) -> bool:
    origin = get_origin(annotation)
    if origin is list:
        return True
    if origin in (Union, UnionType):
        return any(_annotation_is_list(member) for member in get_args(annotation))
    return False


def query_field_multiplicity(
    model_type: type[StrictQueryParameters],
) -> Mapping[str, bool]:
    """Return public query names mapped to whether repeated values are valid."""
    return {
        (field.alias or field_name): _annotation_is_list(field.annotation)
        for field_name, field in model_type.model_fields.items()
    }


def validate_scalar_query_multiplicity(
    model_type: type[StrictQueryParameters],
    items: Iterable[tuple[str, str]],
) -> None:
    """Reject a repeated declared scalar while allowing declared list fields."""
    multiplicity = query_field_multiplicity(model_type)
    seen: set[str] = set()
    for name, _value in items:
        if name not in multiplicity or multiplicity[name]:
            continue
        if name in seen:
            raise DuplicateScalarQueryParameterError(name)
        seen.add(name)


def parse_query_items(
    model_type: type[QueryParametersT],
    items: Iterable[tuple[str, str]],
) -> QueryParametersT:
    """Validate ordered query pairs through one canonical Pydantic schema."""
    pairs = list(items)
    validate_scalar_query_multiplicity(model_type, pairs)
    multiplicity = query_field_multiplicity(model_type)
    values: dict[str, object] = {}
    for name, value in pairs:
        if multiplicity.get(name, False):
            values.setdefault(name, [])
            list_values = values[name]
            if isinstance(list_values, list):
                list_values.append(value)
            continue
        values[name] = value
    return model_type.model_validate(values)


def parse_multidict_query(
    model_type: type[QueryParametersT],
    query_input: object,
) -> QueryParametersT:
    """Adapt a Flask/Werkzeug-style MultiDict to the canonical parser."""
    items_method = getattr(query_input, "items", None)
    if not callable(items_method):
        msg = "query input must provide an items method"
        raise TypeError(msg)
    try:
        items = items_method(multi=True)
    except TypeError as error:
        msg = "query input must preserve repeated keys"
        raise TypeError(msg) from error
    return parse_query_items(model_type, items)
