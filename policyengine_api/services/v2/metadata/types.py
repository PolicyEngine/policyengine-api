"""Framework-independent data exchanged by v2 metadata layers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Generic, Literal, NamedTuple, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue


@dataclass(frozen=True)
class ParameterFilter:
    """Which parameters a listing keeps.

    ``search`` keeps parameters whose name, label or description contains it,
    ignoring case, and ``names`` the parameters with those exact names.
    """

    search: str | None = None
    names: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ParameterValueFilter:
    """Which current-law parameter values a listing keeps.

    ``parameter_id`` keeps one parameter's values, ``parameter_names`` the
    values of the parameters with those exact names, and ``current`` the values
    in effect on the UTC day of ``now`` (today when ``now`` is None).
    """

    parameter_id: UUID | None = None
    current: bool = False
    now: datetime | None = None
    parameter_names: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ParameterValueSelection:
    """The parameters and effective day a parameter-value read is narrowed to.

    None for any of them leaves the read unnarrowed by it.
    """

    parameter_id: UUID | None
    selected_day: datetime | None
    parameter_names: tuple[str, ...] | None = None


class CurrentLawValueRow(NamedTuple):
    """One current-law value of a parameter, read with the parameter's name."""

    name: str
    value_json: Any
    start_date: datetime
    end_date: datetime | None


class ParameterNodeTextRow(NamedTuple):
    """A parameter node's name, stored label and stored description.

    The label and the description are each None when the node has none.
    """

    name: str
    label: str | None
    description: str | None


@dataclass(frozen=True)
class MetadataParameterSearchFile:
    """A catalog version's stored parameter search file and what identifies it.

    ``compressed_content`` is gzip-compressed JSON; ``content_sha256`` is the
    SHA-256 of the uncompressed JSON, so it names the content whichever
    encoding a response uses.
    """

    policyengine_version: str
    file_format: int
    compressed_content: bytes
    content_sha256: str
    uncompressed_size: int
    compressed_size: int


@dataclass(frozen=True)
class ParameterTreeLevel:
    """Which level of a catalog version's parameter tree a listing reads.

    ``parent_path`` names the node whose direct children are listed ("" for
    the top level); ``reform_changeable`` keeps only the children a reform can
    change, sorted by label, with child counts that count only those.
    """

    parent_path: str = ""
    reform_changeable: bool = False


class StrictResponseModel(BaseModel):
    """Base for metadata results that rejects unknown fields and non-finite numbers."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class MetadataRegionType(StrEnum):
    """The geographic level of a region."""

    NATIONAL = "national"
    COUNTRY = "country"
    STATE = "state"
    CONGRESSIONAL_DISTRICT = "congressional_district"
    CONSTITUENCY = "constituency"
    LOCAL_AUTHORITY = "local_authority"
    CITY = "city"
    PLACE = "place"


class MetadataModel(StrictResponseModel):
    """A country's tax-benefit model in the selected PolicyEngine.py catalog."""

    id: UUID
    name: str
    description: str | None


class MetadataModelVersion(StrictResponseModel):
    """One published version of a country's tax-benefit model."""

    id: UUID
    model_id: UUID
    version: str
    description: str | None


class MetadataEnumValue(StrictResponseModel):
    """One value of an enum variable: its stored name and its display label.

    The label keeps the type the country package declares it with.
    """

    value: str
    label: str | int | float | bool | None


class MetadataVariable(StrictResponseModel):
    """A variable the tax-benefit model computes or accepts as input.

    adds and subtracts, when present, list the variables summed into or
    subtracted from this one. When the model takes that list from a
    parameter, adds_parameter_path or subtracts_parameter_path names the
    parameter, whose dated values give the list for each year (adds and
    subtracts hold its value on 2025-01-01). unit is the country package's
    unit (for example ``currency-USD``) and definition_period the period a
    value covers (``year``, ``month`` or ``eternity``). The catalog format 2
    fields (is_input_variable, hidden_input, module_name, the two parameter
    paths, enum_values, unit and definition_period) are null in versions
    published before that format.
    """

    id: UUID
    name: str
    label: str | None
    entity: str
    description: str | None
    data_type: str | None
    possible_values: list[str] | None
    default_value: JsonValue
    adds: list[str] | None
    subtracts: list[str] | None
    is_input_variable: bool | None
    hidden_input: bool | None
    module_name: str | None
    adds_parameter_path: str | None
    subtracts_parameter_path: str | None
    enum_values: list[MetadataEnumValue] | None
    unit: str | None
    definition_period: str | None


class MetadataParameterSummary(StrictResponseModel):
    """A policy or dynamic parameter, described without its values.

    A policy parameter's current-law values are listed by GET
    /v2/parameter-values, and a dynamic parameter's by GET
    /v2/dynamic-parameter-values. economy and household say whether a reform
    of an economy or of a household may change it; they are null in versions
    published before catalog format 2. A dynamic may set a dynamic parameter
    when either is true. period is the period a policy parameter's value
    covers, in the country package's words (for example ``month`` or
    ``year``). It is null when the package states none, in versions published
    from a PolicyEngine.py release without it, and for every dynamic
    parameter.
    """

    id: UUID
    name: str
    label: str | None
    description: str | None
    data_type: str | None
    unit: str | None
    period: str | None
    economy: bool | None
    household: bool | None


class MetadataCanonicalParameterValue(StrictResponseModel):
    """One current-law value of a parameter.

    The value applies from start_date until end_date, or indefinitely when
    end_date is null.
    """

    id: UUID
    parameter_id: UUID
    value: JsonValue
    start_date: datetime
    end_date: datetime | None


class MetadataDataset(StrictResponseModel):
    """A named input dataset available to the selected model version.

    These datasets are logical inputs, so storage_path is always null and
    is_output_dataset is always false.
    """

    id: UUID
    name: str
    description: str | None
    year: int
    storage_path: None = None
    is_output_dataset: Literal[False] = False


class MetadataRegion(StrictResponseModel):
    """A region the model can simulate, such as a country, state or constituency.

    When requires_filter is true, filter_strategy says how the region selects
    households of its default dataset. With "row_filter", it keeps the
    households whose filter_field column equals filter_value (or is in it,
    when filter_value is a JSON list).
    """

    id: UUID
    code: str
    label: str
    region_type: MetadataRegionType
    requires_filter: bool
    filter_field: str | None
    filter_value: str | None
    filter_strategy: str | None
    parent_code: str | None
    state_code: str | None
    state_name: str | None
    default_dataset_id: UUID


class MetadataRegionOption(StrictResponseModel):
    """A region that can be chosen for an economy calculation; name is its code."""

    name: str
    label: str
    type: MetadataRegionType


class MetadataTimePeriodOption(StrictResponseModel):
    """A year that can be chosen for an economy calculation."""

    name: int
    label: str


class MetadataDatasetOption(StrictResponseModel):
    """The national dataset, offered as the default for an economy calculation."""

    name: str
    label: str
    default: Literal[True] = True


class MetadataModelVersionDetail(MetadataModelVersion):
    """A model version, with its current-law policy id and the years offered."""

    current_law_id: int
    metadata_time_periods: list[int]


class MetadataParameterChild(StrictResponseModel):
    """A direct child in the parameter tree.

    A node has a child_count and a logical_parameter_count: how many logical
    parameters of its tree are at or below it, by the model explorer's rule (a
    schedule's brackets and a breakdown's cases are one; see
    ``policyengine_api.data.v2.catalog.parameter_tree``), whichever group the
    explorer shows them in. The latter is the same in both views, and null for
    a node of a version whose stored tree was written without counts. A
    parameter leaf carries the parameter's summary, which holds its
    description, and null counts. description is a node's, null when the
    country package states none; it is null for every parameter leaf.
    """

    path: str
    label: str
    description: str | None
    type: Literal["node", "parameter"]
    child_count: int | None = None
    logical_parameter_count: int | None = None
    parameter: MetadataParameterSummary | None = None


ResourceT = TypeVar("ResourceT")


class MetadataPageResult(StrictResponseModel, Generic[ResourceT]):
    """One page of a metadata collection; has_more says whether a later page exists."""

    policyengine_version: str
    items: list[ResourceT]
    offset: int
    limit: int
    has_more: bool


class MetadataDetailResult(StrictResponseModel, Generic[ResourceT]):
    """One metadata item, with the PolicyEngine.py version it was read from."""

    policyengine_version: str
    item: ResourceT


class MetadataModelSelectionResult(StrictResponseModel):
    """A country's model together with the model version selected for the request."""

    policyengine_version: str
    model: MetadataModel
    model_version: MetadataModelVersionDetail


class MetadataEconomyOptionsResult(StrictResponseModel):
    """The choices for configuring an economy calculation.

    It lists the selectable regions, years and datasets, and the id of the
    current-law policy to use as a baseline.
    """

    policyengine_version: str
    current_law_id: int
    region: list[MetadataRegionOption]
    time_period: list[MetadataTimePeriodOption]
    datasets: list[MetadataDatasetOption]


class MetadataEntity(StrictResponseModel):
    """A kind of member a household holds, such as a person or a tax unit.

    plural is the key the household's members of this kind are listed under,
    and is_person marks the entity every household input about a person uses.
    """

    key: str
    plural: str
    is_person: bool


class MetadataEconomyOptions(StrictResponseModel):
    """The region, year and dataset choices for an economy calculation.

    Every list is empty for a catalog without regions, such as a
    household-only country's, which offers no economy calculation.
    """

    region: list[MetadataRegionOption]
    time_period: list[MetadataTimePeriodOption]
    datasets: list[MetadataDatasetOption]


class MetadataSPMAvailability(StrictResponseModel):
    """Whether a catalog version offers SPM settings for a household.

    When ``available``, ``settings_schema`` is the JSON schema of a
    household's ``spm`` selection and ``defaults`` the certified selection
    that applies to every field a household leaves out. A version without
    them (any country but the US, or a bundle without certified SPM
    support) is not available, and both are null. ``available`` is null
    while catalog publication has not recorded the version's availability,
    because the simulation service didn't serve its PolicyEngine.py version
    or its versions couldn't be read: whether it offers SPM settings is not
    known yet.
    """

    available: bool | None
    settings_schema: dict[str, JsonValue] | None = None
    defaults: dict[str, JsonValue] | None = None


class MetadataModelCatalogResult(StrictResponseModel):
    """The small parts of one catalog version, read when a client starts.

    policyengine_version names the selected catalog version, so a client can
    request its other parts for that exact version. catalog_format is null,
    and entities and basic_inputs are empty, for a version published before
    catalog format 2. ``spm`` says whether the version offers SPM settings.
    Variables, parameters and their values are served by their own routes.
    """

    policyengine_version: str
    catalog_format: int | None
    model: MetadataModel
    model_version: MetadataModelVersionDetail
    entities: list[MetadataEntity]
    basic_inputs: list[str]
    regions: list[MetadataRegion]
    datasets: list[MetadataDataset]
    economy_options: MetadataEconomyOptions
    spm: MetadataSPMAvailability


class MetadataDatedValue(StrictResponseModel):
    """A current-law parameter value from start_date until end_date.

    A null end_date means the value applies until a later value starts, or
    indefinitely.
    """

    start_date: datetime
    end_date: datetime | None
    value: JsonValue


class MetadataCatalogVariablesResult(StrictResponseModel):
    """Every variable of one catalog version, in name order.

    part_parameter_values has an entry for each parameter path a variable's
    adds_parameter_path or subtracts_parameter_path names: that parameter's
    current-law values in start-date order, or an empty list when the
    catalog has no such parameter.
    """

    policyengine_version: str
    catalog_format: int | None
    variables: list[MetadataVariable]
    part_parameter_values: dict[str, list[MetadataDatedValue]]


class MetadataCatalogParameter(MetadataParameterSummary):
    """A parameter with its current-law values in start-date order."""

    values: list[MetadataDatedValue]


class MetadataCatalogParametersResult(StrictResponseModel):
    """Requested parameters of one catalog version, in name order.

    node_labels maps each ancestor of a requested parameter that the version
    stores as a parameter node to the node's stored label (null when it has
    none), for breadcrumbs; a bracket index such as ``rates[0]`` counts as a
    child of its schedule ``rates``. missing_names lists requested names the
    version has no parameter for.
    """

    policyengine_version: str
    catalog_format: int | None
    parameters: list[MetadataCatalogParameter]
    node_labels: dict[str, str | None]
    missing_names: list[str]
