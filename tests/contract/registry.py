from __future__ import annotations

from dataclasses import dataclass

AUTHORIZATION_HEADER = "Authorization"
UNAUTHENTICATED_USER_HEADER = "PolicyEngine-Unauthenticated-User"
USER_AUTH_HEADERS = (AUTHORIZATION_HEADER,)
UNAUTHENTICATED_USER_HEADERS = (UNAUTHENTICATED_USER_HEADER,)
# Each user-owned request is recorded once per credential that can make it.
ACCOUNT_CREDENTIAL_HEADERS = (USER_AUTH_HEADERS, UNAUTHENTICATED_USER_HEADERS)


@dataclass(frozen=True)
class ContractRequest:
    method: str
    path: str
    expected_status: int
    stable_response_fields: tuple[str, ...]
    route_group: str
    # Request headers the route requires, by name. User-owned routes require
    # "Authorization: Bearer <Auth0 user access token>" from a signed-in user,
    # or "PolicyEngine-Unauthenticated-User: <browser UUID>" from a
    # signed-out browser.
    headers: tuple[str, ...] = ()


def _association_item_fields(*names: str) -> tuple[str, ...]:
    return (
        "status",
        "message",
        "result.item.id",
        "result.item.country_id",
        "result.item.user_id",
        *(f"result.item.{name}" for name in names),
        "result.item.created_at",
        "result.item.updated_at",
    )


PAGE_FIELDS = (
    "status",
    "message",
    "result.items",
    "result.offset",
    "result.limit",
    "result.has_more",
)


def _association_requests(
    resource: str,
    *,
    route_group: str,
    item_fields: tuple[str, ...],
    patch_fields: tuple[str, ...],
    headers: tuple[str, ...],
) -> tuple[ContractRequest, ...]:
    detail_path = f"/v2/{resource}/{{association_id}}?country_id=us"
    return (
        ContractRequest(
            method="POST",
            path=f"/v2/{resource}?country_id=us",
            expected_status=201,
            stable_response_fields=item_fields,
            route_group=route_group,
            headers=headers,
        ),
        ContractRequest(
            method="GET",
            path=detail_path,
            expected_status=200,
            stable_response_fields=item_fields,
            route_group=route_group,
            headers=headers,
        ),
        ContractRequest(
            method="GET",
            path=f"/v2/{resource}?country_id=us",
            expected_status=200,
            stable_response_fields=PAGE_FIELDS,
            route_group=route_group,
            headers=headers,
        ),
        ContractRequest(
            method="PATCH",
            path=detail_path,
            expected_status=200,
            stable_response_fields=(
                "status",
                "message",
                "result.item.id",
                *(f"result.item.{name}" for name in patch_fields),
                "result.item.updated_at",
            ),
            route_group=route_group,
            headers=headers,
        ),
        ContractRequest(
            method="DELETE",
            path=detail_path,
            expected_status=204,
            stable_response_fields=(),
            route_group=route_group,
            headers=headers,
        ),
    )


USER_REPORT_HOUSEHOLD_ITEM_FIELDS = (
    "status",
    "message",
    *(
        f"result.item.{name}"
        for name in (
            "id",
            "user_report_id",
            "user_household_id",
            "year",
            "report_id",
            "household_id",
            "current_run_id",
            "created_at",
            "updated_at",
        )
    ),
)


def _user_report_household_requests(
    headers: tuple[str, ...],
) -> tuple[ContractRequest, ...]:
    """Return the requests for a user-report association's household links."""
    collection_path = "/v2/user-reports/{user_report_id}/households?country_id=us"
    detail_path = "/v2/user-reports/{user_report_id}/households/{link_id}?country_id=us"
    return (
        ContractRequest(
            method="GET",
            path=collection_path,
            expected_status=200,
            stable_response_fields=("status", "message", "result.items"),
            route_group="report",
            headers=headers,
        ),
        ContractRequest(
            method="POST",
            path=collection_path,
            expected_status=201,
            stable_response_fields=USER_REPORT_HOUSEHOLD_ITEM_FIELDS,
            route_group="report",
            headers=headers,
        ),
        ContractRequest(
            method="PATCH",
            path=detail_path,
            expected_status=200,
            stable_response_fields=USER_REPORT_HOUSEHOLD_ITEM_FIELDS,
            route_group="report",
            headers=headers,
        ),
        ContractRequest(
            method="DELETE",
            path=detail_path,
            expected_status=204,
            stable_response_fields=(),
            route_group="report",
            headers=headers,
        ),
    )


def _user_association_requests(
    resource: str,
    *,
    route_group: str,
    item_fields: tuple[str, ...],
    patch_fields: tuple[str, ...],
) -> tuple[ContractRequest, ...]:
    return tuple(
        request
        for headers in ACCOUNT_CREDENTIAL_HEADERS
        for request in _association_requests(
            resource,
            route_group=route_group,
            item_fields=item_fields,
            patch_fields=patch_fields,
            headers=headers,
        )
    )


@dataclass(frozen=True)
class WorkflowContract:
    name: str
    current_contract: str
    future_owner_pr: str
    requests: tuple[ContractRequest, ...]


APP_V2_WORKFLOW_CONTRACTS: tuple[WorkflowContract, ...] = (
    WorkflowContract(
        name="policy_save_search",
        current_contract="api_v1_compatible",
        future_owner_pr="PR 10: Policy Migration",
        requests=(
            ContractRequest(
                method="POST",
                path="/us/policy",
                expected_status=201,
                stable_response_fields=("status", "message", "result.policy_id"),
                route_group="policy",
            ),
            ContractRequest(
                method="GET",
                path="/us/policy/{policy_id}",
                expected_status=200,
                stable_response_fields=("status", "message", "result"),
                route_group="policy",
            ),
        ),
    ),
    WorkflowContract(
        name="policy_resources_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 10: Policy Migration",
        requests=(
            ContractRequest(
                method="POST",
                path="/v2/policies?country_id=us",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.tax_benefit_model_id",
                    "result.item.parameter_values",
                    "result.item.created_at",
                    "result.item.updated_at",
                    "result.item.missing_parameters",
                ),
                route_group="policy",
            ),
            ContractRequest(
                method="GET",
                path="/v2/policies/{policy_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.tax_benefit_model_id",
                    "result.item.parameter_values",
                    "result.item.created_at",
                    "result.item.updated_at",
                    "result.item.missing_parameters",
                ),
                route_group="policy",
            ),
            ContractRequest(
                method="GET",
                path="/v2/policies?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.items",
                    "result.offset",
                    "result.limit",
                    "result.has_more",
                ),
                route_group="policy",
            ),
        ),
    ),
    WorkflowContract(
        name="dynamic_resources_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="Dynamics stored like policies",
        requests=(
            ContractRequest(
                method="POST",
                path="/v2/dynamics?country_id=us",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.tax_benefit_model_id",
                    "result.item.parameter_values",
                    "result.item.created_at",
                    "result.item.updated_at",
                    "result.item.missing_parameters",
                ),
                route_group="policy",
            ),
            ContractRequest(
                method="GET",
                path="/v2/dynamics/{dynamic_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.tax_benefit_model_id",
                    "result.item.parameter_values",
                    "result.item.created_at",
                    "result.item.updated_at",
                    "result.item.missing_parameters",
                ),
                route_group="policy",
            ),
        ),
    ),
    WorkflowContract(
        name="user_policy_associations_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 12A: User Login and v1-Anchored User Associations",
        requests=_user_association_requests(
            "user-policies",
            route_group="policy",
            item_fields=_association_item_fields(
                "policy_id",
                "legacy_policy_id",
                "name",
                "description",
                "baseline",
                "provenance",
                "archived",
            ),
            patch_fields=(
                "legacy_policy_id",
                "policy_id",
                "name",
                "description",
                "baseline",
                "provenance",
                "archived",
            ),
        ),
    ),
    WorkflowContract(
        name="user_dynamic_associations_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="Users' saved dynamics",
        requests=_user_association_requests(
            "user-dynamics",
            route_group="policy",
            item_fields=_association_item_fields(
                "dynamic_id", "name", "description", "archived"
            ),
            patch_fields=("dynamic_id", "name", "description", "archived"),
        ),
    ),
    WorkflowContract(
        name="household_save_read",
        current_contract="api_v1_compatible",
        future_owner_pr="PR 11: Household Migration",
        requests=(
            ContractRequest(
                method="POST",
                path="/us/household",
                expected_status=201,
                stable_response_fields=("status", "message", "result.household_id"),
                route_group="household",
            ),
            ContractRequest(
                method="GET",
                path="/us/household/{household_id}",
                expected_status=200,
                stable_response_fields=("status", "message", "result"),
                route_group="household",
            ),
        ),
    ),
    WorkflowContract(
        name="household_resources_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 11: Household Migration",
        requests=(
            ContractRequest(
                method="POST",
                path="/v2/households?country_id=us",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.default_year",
                    "result.item.household_data",
                    "result.item.created_at",
                    "result.item.updated_at",
                ),
                route_group="household",
            ),
            ContractRequest(
                method="GET",
                path="/v2/households/{household_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.default_year",
                    "result.item.household_data",
                    "result.item.created_at",
                    "result.item.updated_at",
                ),
                route_group="household",
            ),
        ),
    ),
    WorkflowContract(
        name="household_calculations_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="Stored-household calculations through the simulation service",
        requests=(
            ContractRequest(
                method="POST",
                path="/v2/household-calculations",
                expected_status=202,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.calculation_id",
                    "result.item.status",
                    "result.item.country_id",
                    "result.item.household_id",
                    "result.item.policy_id",
                    "result.item.dynamic_id",
                    "result.item.year",
                ),
                route_group="household",
            ),
            ContractRequest(
                method="GET",
                path="/v2/household-calculations/{calculation_id}",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.calculation_id",
                    "result.item.country_id",
                    "result.item.household_id",
                    "result.item.policy_id",
                    "result.item.dynamic_id",
                    "result.item.year",
                    "result.item.catalog_version_id",
                    "result.item.country_package_version",
                    "result.item.policyengine_version",
                    "result.item.status",
                    "result.item.created_at",
                    "result.item.started_at",
                    "result.item.completed_at",
                    "result.item.result",
                    "result.item.error",
                ),
                route_group="household",
            ),
        ),
    ),
    WorkflowContract(
        name="user_household_associations_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 12A: User Login and v1-Anchored User Associations",
        requests=_user_association_requests(
            "user-households",
            route_group="household",
            item_fields=_association_item_fields(
                "household_id",
                "legacy_household_id",
                "name",
                "description",
                "archived",
            ),
            patch_fields=(
                "legacy_household_id",
                "household_id",
                "name",
                "description",
                "archived",
            ),
        ),
    ),
    WorkflowContract(
        name="user_simulation_associations_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 12A: User Login and v1-Anchored User Associations",
        requests=_user_association_requests(
            "user-simulations",
            route_group="simulation",
            item_fields=_association_item_fields(
                "simulation_id",
                "legacy_simulation_id",
                "name",
                "description",
            ),
            patch_fields=(
                "simulation_id",
                "legacy_simulation_id",
                "name",
                "description",
            ),
        ),
    ),
    WorkflowContract(
        name="user_report_associations_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 12A: User Login and v1-Anchored User Associations",
        requests=(
            *_user_association_requests(
                "user-reports",
                route_group="report",
                item_fields=_association_item_fields(
                    "report_id",
                    "legacy_report_id",
                    "name",
                    "description",
                    "user_policy_id",
                    "baseline_user_policy_id",
                    "source_note",
                    "provisions",
                    "validation",
                    "budget_window_years",
                    "last_run_at",
                    "current_run_id",
                    "owner_chooses_run",
                    "copied_from_user_report_id",
                    "archived",
                    "show_households",
                ),
                patch_fields=(
                    "report_id",
                    "legacy_report_id",
                    "name",
                    "description",
                    "user_policy_id",
                    "baseline_user_policy_id",
                    "source_note",
                    "provisions",
                    "validation",
                    "budget_window_years",
                    "last_run_at",
                    "current_run_id",
                    "archived",
                    "show_households",
                ),
            ),
            # A saved report's ID is its shareable link: anyone can read it,
            # with no credential, minus the owner and the owner's links.
            ContractRequest(
                method="GET",
                path="/v2/shared-reports/{association_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.report_id",
                    "result.item.legacy_report_id",
                    "result.item.name",
                    "result.item.source_note",
                    "result.item.provisions",
                    "result.item.validation",
                    "result.item.budget_window_years",
                    "result.item.baseline_reform",
                    "result.item.last_run_at",
                    "result.item.current_run_id",
                    "result.item.owner_chooses_run",
                    "result.item.archived",
                    "result.item.created_at",
                    "result.item.updated_at",
                    "result.item.households",
                ),
                route_group="report",
            ),
            # The user-household associations linked to a society-wide
            # user-report association, each calculated in a household report.
            *(
                request
                for headers in ACCOUNT_CREDENTIAL_HEADERS
                for request in _user_report_household_requests(headers)
            ),
        ),
    ),
    WorkflowContract(
        name="user_account_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="PR 12A: User Login and v1-Anchored User Associations",
        requests=(
            *(
                ContractRequest(
                    method="GET",
                    path="/v2/me?country_id=us",
                    expected_status=200,
                    stable_response_fields=(
                        "status",
                        "message",
                        "result.item.id",
                        "result.item.user_type",
                        "result.item.primary_country",
                        "result.item.first_name",
                        "result.item.last_name",
                        "result.item.email",
                        "result.item.created_at",
                        "result.latest_type_change",
                    ),
                    route_group="user_profile",
                    headers=headers,
                )
                for headers in ACCOUNT_CREDENTIAL_HEADERS
            ),
            ContractRequest(
                method="PATCH",
                path="/v2/me?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.primary_country",
                    "result.item.first_name",
                    "result.item.last_name",
                ),
                route_group="user_profile",
                headers=USER_AUTH_HEADERS,
            ),
            *(
                ContractRequest(
                    method="GET",
                    path="/v2/me/export?country_id=us",
                    expected_status=200,
                    stable_response_fields=(
                        "status",
                        "message",
                        "result.user",
                        "result.policies",
                        "result.dynamics",
                        "result.households",
                        "result.simulations",
                        "result.reports",
                        "result.user_report_households",
                    ),
                    route_group="user_profile",
                    headers=headers,
                )
                for headers in ACCOUNT_CREDENTIAL_HEADERS
            ),
            ContractRequest(
                method="POST",
                path="/v2/me/upgrade?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.user_type",
                    "result.item.primary_country",
                    "result.outcome",
                ),
                route_group="user_profile",
                headers=(AUTHORIZATION_HEADER, UNAUTHENTICATED_USER_HEADER),
            ),
            ContractRequest(
                method="POST",
                path="/v2/me/invitations/accept?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.user_type",
                    "result.item.previous_user_type",
                    "result.item.type_changed",
                ),
                route_group="user_profile",
                headers=USER_AUTH_HEADERS,
            ),
            ContractRequest(
                method="POST",
                path="/v2/me/type-changes/{type_change_id}/dismiss?country_id=us",
                expected_status=204,
                stable_response_fields=(),
                route_group="user_profile",
                headers=USER_AUTH_HEADERS,
            ),
            *(
                ContractRequest(
                    method="DELETE",
                    path="/v2/me?country_id=us",
                    expected_status=204,
                    stable_response_fields=(),
                    route_group="user_profile",
                    headers=headers,
                )
                for headers in ACCOUNT_CREDENTIAL_HEADERS
            ),
        ),
    ),
    WorkflowContract(
        name="household_calculate",
        current_contract="api_v1_compatible",
        future_owner_pr="PR 13: Household Calculation Compute Cutover",
        requests=(
            ContractRequest(
                method="POST",
                path="/us/calculate",
                expected_status=200,
                stable_response_fields=("status", "message", "result"),
                route_group="household",
            ),
        ),
    ),
    WorkflowContract(
        name="region_selection",
        current_contract="api_v1_compatible",
        future_owner_pr=(
            "PR 9: v2 Metadata, Regions, Datasets, Parameters, and Variables"
        ),
        requests=(
            ContractRequest(
                method="GET",
                path="/us/metadata",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "result.current_law_id",
                    "result.economy_options.region",
                    "result.economy_options.time_period",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path="/uk/metadata",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "result.current_law_id",
                    "result.economy_options.region",
                    "result.economy_options.time_period",
                ),
                route_group="metadata",
            ),
        ),
    ),
    WorkflowContract(
        name="country_selection_v2",
        current_contract="typed_v2_resources",
        future_owner_pr="Countries table and one country list in code",
        requests=(
            ContractRequest(
                method="GET",
                path="/v2/countries",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.items",
                    "result.items.id",
                    "result.items.household_enabled",
                    "result.items.society_wide_enabled",
                    "result.items.current_versions",
                ),
                route_group="metadata",
            ),
        ),
    ),
    WorkflowContract(
        name="detailed_save_reports_v2",
        current_contract="typed_v2_resources",
        future_owner_pr=(
            "C1 · 8: v2 simulations and economy reports; C1 · 16: household reports"
        ),
        requests=(
            ContractRequest(
                method="POST",
                path="/v2/reports?country_id=us",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.country_id",
                    "result.item.kind",
                    "result.item.status",
                    "result.item.run",
                    "result.item.current_versions",
                    "result.item.result",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="GET",
                path="/v2/reports?country_id=us&report_id={report_id}",
                expected_status=200,
                stable_response_fields=("status", "message", "result.items"),
                route_group="report",
            ),
            ContractRequest(
                method="GET",
                path="/v2/reports/{report_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.kind",
                    "result.item.status",
                    "result.item.run",
                    "result.item.current_versions",
                    "result.item.result",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="GET",
                path="/v2/reports/{report_id}/survey-households?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.report_id",
                    "result.run_id",
                    "result.year",
                    "result.household_count",
                    "result.household_weight",
                    "result.household_count_people",
                    "result.congressional_district_geoid",
                    "result.household_income_decile",
                    "result.baseline_household_net_income",
                    "result.reform_household_net_income",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="POST",
                path="/v2/reports/{report_id}/runs?country_id=us",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.status",
                    "result.item.run",
                    "result.item.current_versions",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="GET",
                path="/v2/reports/{report_id}/runs?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.report_id",
                    "result.kind",
                    "result.items",
                    "result.current_versions",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="POST",
                path=(
                    "/v2/reports/{report_id}/runs/{run_id}/household-calculations"
                    "?country_id=us"
                ),
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.baseline.id",
                    "result.baseline.status",
                    "result.baseline.variables",
                    "result.baseline.axes",
                    "result.reform",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="GET",
                path="/v2/household-run-calculations/{calculation_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.status",
                    "result.item.variables",
                    "result.item.axes",
                    "result.item.result",
                    "result.item.error_message",
                    "result.item.created_at",
                    "result.item.completed_at",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="POST",
                path="/v2/simulations?country_id=us",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.kind",
                    "result.item.status",
                    "result.item.run",
                ),
                route_group="simulation",
            ),
            ContractRequest(
                method="GET",
                path="/v2/simulations/{simulation_id}?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.item.id",
                    "result.item.status",
                    "result.item.run",
                    "result.item.current_versions",
                ),
                route_group="simulation",
            ),
        ),
    ),
    WorkflowContract(
        name="metadata_resources_v2_preview",
        current_contract="typed_v2_resources",
        future_owner_pr="Later metadata read cutover and v2 route-prefix removal",
        requests=(
            *(
                ContractRequest(
                    method="GET",
                    path=path,
                    expected_status=200,
                    stable_response_fields=(
                        "status",
                        "message",
                        "result.policyengine_version",
                        "result.items",
                        "result.offset",
                        "result.limit",
                        "result.has_more",
                    ),
                    route_group="metadata",
                )
                for path in (
                    "/v2/tax-benefit-models?country_id=us",
                    "/v2/tax-benefit-model-versions?country_id=us",
                    "/v2/variables?country_id=us",
                    "/v2/parameters?country_id=us",
                    "/v2/parameters/children?country_id=us&parent_path=gov",
                    "/v2/parameter-values?country_id=us",
                    "/v2/dynamic-parameters?country_id=us",
                    (
                        "/v2/dynamic-parameters/children?country_id=us"
                        "&parent_path=simulation&settable=true"
                    ),
                    "/v2/dynamic-parameter-values?country_id=us",
                    "/v2/datasets?country_id=us",
                    "/v2/regions?country_id=us",
                )
            ),
            *(
                ContractRequest(
                    method="GET",
                    path=path,
                    expected_status=200,
                    stable_response_fields=(
                        "status",
                        "message",
                        "result.policyengine_version",
                        "result.item",
                    ),
                    route_group="metadata",
                )
                for path in (
                    "/v2/tax-benefit-models/{model_id}?country_id=us",
                    "/v2/tax-benefit-model-versions/{version_id}?country_id=us",
                    "/v2/variables/{variable_id}?country_id=us",
                    "/v2/parameters/{parameter_id}?country_id=us",
                    "/v2/parameter-values/{value_id}?country_id=us",
                    "/v2/dynamic-parameters/{parameter_id}?country_id=us",
                    "/v2/dynamic-parameter-values/{value_id}?country_id=us",
                    "/v2/datasets/{dataset_id}?country_id=us",
                    "/v2/regions/{region_id}?country_id=us",
                    "/v2/regions/by-code/state/ca?country_id=us",
                )
            ),
            ContractRequest(
                method="GET",
                path="/v2/parameters/search-file?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "format",
                    "country_id",
                    "policyengine_version",
                    "parameters",
                    "other_parameters",
                    "nodes",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path="/v2/tax-benefit-models/by-country/us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.policyengine_version",
                    "result.model",
                    "result.model_version",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path="/v2/economy-options?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.policyengine_version",
                    "result.current_law_id",
                    "result.region",
                    "result.time_period",
                    "result.datasets",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path="/v2/model-catalog?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.policyengine_version",
                    "result.catalog_format",
                    "result.entities",
                    "result.basic_inputs",
                    "result.regions",
                    "result.datasets",
                    "result.economy_options",
                    "result.spm",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path="/v2/model-catalog/variables?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.policyengine_version",
                    "result.catalog_format",
                    "result.variables",
                    "result.part_parameter_values",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path=(
                    "/v2/model-catalog/parameters?country_id=us"
                    "&name=gov.irs.income.bracket.rates.1"
                ),
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.policyengine_version",
                    "result.catalog_format",
                    "result.parameters",
                    "result.node_labels",
                    "result.missing_names",
                ),
                route_group="metadata",
            ),
            ContractRequest(
                method="GET",
                path="/v2/model-catalog/dynamic-parameters?country_id=us",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.policyengine_version",
                    "result.catalog_format",
                    "result.parameters",
                    "result.node_labels",
                ),
                route_group="metadata",
            ),
        ),
    ),
    WorkflowContract(
        name="simulation_submit_poll",
        current_contract="api_v1_compatible",
        future_owner_pr="PR 13: Household Calculation Compute Cutover",
        requests=(
            ContractRequest(
                method="POST",
                path="/us/simulation",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.id",
                    "result.status",
                ),
                route_group="simulation",
            ),
            ContractRequest(
                method="GET",
                path="/us/simulation/{simulation_id}",
                expected_status=200,
                stable_response_fields=("status", "message", "result"),
                route_group="simulation",
            ),
        ),
    ),
    WorkflowContract(
        name="report_create_poll",
        current_contract="api_v1_compatible",
        future_owner_pr="PR 14: Economy Simulation and Economic Impact Compute Cutover",
        requests=(
            ContractRequest(
                method="POST",
                path="/us/report",
                expected_status=201,
                stable_response_fields=(
                    "status",
                    "message",
                    "result.id",
                    "result.status",
                ),
                route_group="report",
            ),
            ContractRequest(
                method="GET",
                path="/us/report/{report_id}",
                expected_status=200,
                stable_response_fields=("status", "message", "result"),
                route_group="report",
            ),
        ),
    ),
    WorkflowContract(
        name="budget_window_submit_poll",
        current_contract="api_v1_compatible",
        future_owner_pr="PR 15: Budget-Window and Remaining Simulation API Migration",
        requests=(
            ContractRequest(
                method="GET",
                path="/us/economy/{policy_id}/over/{baseline_policy_id}/budget-window?region=us&start_year=2026&window_size=1",
                expected_status=200,
                stable_response_fields=(
                    "status",
                    "result.kind",
                    "progress",
                    "completed_years",
                    "computing_years",
                    "queued_years",
                    "error",
                ),
                route_group="economy",
            ),
        ),
    ),
)

APP_V2_ROUTE_CONTRACTS = tuple(
    request for workflow in APP_V2_WORKFLOW_CONTRACTS for request in workflow.requests
)

APP_V1_COMPATIBLE_ROUTE_CONTRACTS = tuple(
    request
    for workflow in APP_V2_WORKFLOW_CONTRACTS
    if workflow.current_contract == "api_v1_compatible"
    for request in workflow.requests
)
