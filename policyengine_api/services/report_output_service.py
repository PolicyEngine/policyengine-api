"""v1 report outputs, with every write mirrored into the report's run history."""

import json
from dataclasses import dataclass
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from policyengine_api.constants import get_report_output_cache_version
from policyengine_api.data.orm import get_v1_session_factory
from policyengine_api.data.v1_models import ReportOutput, ReportOutputRun, Simulation
from policyengine_api.json_types import JSONObject, JSONValue
from policyengine_api.services.economy_service import EconomyService
from policyengine_api.services.report_economy_results import (
    EconomyResultNotReadyError,
    FinishedEconomicImpacts,
    economic_impact_requests,
)
from policyengine_api.services.report_output_runs import (
    ReportOutputRunHistoryMixin,
)
from policyengine_api.services.report_run_service import (
    ReportRunService,
)
from policyengine_api.services.report_spec_service import (
    ECONOMY_REPORT_KINDS,
    ReportSpecService,
)
from policyengine_api.services.result_finality import has_final_result
from policyengine_api.services.simulation_service import SimulationService
from policyengine_api.spm import (
    SPMComparisonProvenance,
    error_message,
)
from policyengine_api.utils.population_identity import is_geography


def _canonicalize_annual_spm_output(
    output: JSONObject,
    *,
    expected_year: str | None,
) -> JSONObject:
    """Validate and serialize compact SPM provenance on one economy result."""
    if "spm_config" in output:
        msg = "Completed US economy output must not include legacy spm_config"
        raise ValueError(msg)
    if "spm_provenance" not in output:
        msg = "Completed US economy output requires SPM provenance"
        raise ValueError(msg)

    comparison = SPMComparisonProvenance.model_validate(output["spm_provenance"])
    if expected_year is not None and any(
        expected_year not in execution.receipt.years
        for execution in (comparison.baseline, comparison.reform)
    ):
        msg = "SPM receipt does not cover the report year"
        raise ValueError(msg)
    return {
        **output,
        "spm_provenance": cast(
            "JSONValue",
            comparison.model_dump(mode="json", by_alias=True),
        ),
    }


def _canonicalize_society_wide_spm_output(
    output: object,
    *,
    expected_year: str | None,
) -> object:
    """Validate compact annual or budget-window society-wide SPM output."""
    if not isinstance(output, dict):
        return output
    typed_output = cast("JSONObject", output)
    if output.get("kind") != "budgetWindow":
        return _canonicalize_annual_spm_output(
            typed_output,
            expected_year=expected_year,
        )

    annual_impacts = output.get("annualImpacts")
    if not isinstance(annual_impacts, list):
        msg = "SPM budget-window output requires annual impact objects"
        raise TypeError(msg)
    canonical_rows: list[JSONValue] = []
    for row in annual_impacts:
        if not isinstance(row, dict):
            msg = "SPM budget-window output requires annual impact objects"
            raise TypeError(msg)
        row_year = row.get("year")
        canonical_rows.append(
            _canonicalize_annual_spm_output(
                cast("JSONObject", row),
                expected_year=str(row_year) if row_year is not None else None,
            )
        )
    return {**typed_output, "annualImpacts": canonical_rows}


class InvalidReportOutputIdError(Exception):
    """Raised when a report output ID is not a non-negative integer."""


@dataclass(frozen=True)
class ReportOutputView:
    """A report output as served: the record, the run to display and the ID to report.

    ``has_household_simulation`` says whether a simulation the report names is a
    household's. ``response_id`` is the requested ID when an outdated report was
    redirected to its current equivalent; None means the record's own ID is reported.
    """

    report_output: ReportOutput
    display_run: ReportOutputRun | None
    has_household_simulation: bool
    response_id: int | None = None


@dataclass(frozen=True)
class ReportCreateResult:
    """A report output view and whether this call created the report."""

    view: ReportOutputView
    created: bool


@dataclass(frozen=True)
class ReportUpdateResult:
    """A report output view and whether this call changed it."""

    view: ReportOutputView
    changed: bool


class ReportOutputService(ReportOutputRunHistoryMixin):
    """Report-output orchestration with service-owned transactions."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None = None,
        finished_impacts: FinishedEconomicImpacts | None = None,
    ) -> None:
        """Use this session factory for reports and simulations, or the v1 one.

        ``finished_impacts`` is where an economy report's result comes from: the
        economy service, unless another is given.
        """
        self._injected_session_factory = session_factory
        self._finished_impacts = finished_impacts or EconomyService(
            primary_session_factory=session_factory
        )
        self.report_spec_service = ReportSpecService()
        self.report_run_service = ReportRunService()
        self.simulation_service = SimulationService(session_factory)

    @property
    def _sessions(self) -> sessionmaker[Session]:
        return self._injected_session_factory or get_v1_session_factory()

    @staticmethod
    def _select_report_output(
        session: Session,
        report_output_id: int,
        country_id: str | None = None,
        *,
        for_update: bool = False,
    ) -> ReportOutput | None:
        statement = select(ReportOutput).where(ReportOutput.id == report_output_id)
        if country_id is not None:
            statement = statement.where(ReportOutput.country_id == country_id)
        if for_update:
            statement = statement.with_for_update()
        return session.scalar(statement)

    def _find_existing_report_output(
        self,
        session: Session,
        country_id: str,
        simulation_1_id: int,
        simulation_2_id: int | None = None,
        year: str = "2025",
    ) -> ReportOutput | None:
        return session.scalar(
            select(ReportOutput)
            .where(
                ReportOutput.country_id == country_id,
                ReportOutput.simulation_1_id == simulation_1_id,
                ReportOutput.simulation_2_id == simulation_2_id,
                ReportOutput.year == year,
                ReportOutput.api_version == get_report_output_cache_version(country_id),
            )
            .order_by(ReportOutput.id.desc())
        )

    @staticmethod
    def _require_simulation(
        session: Session, country_id: str, simulation_id: int
    ) -> Simulation:
        simulation = session.scalar(
            select(Simulation).where(
                Simulation.id == simulation_id,
                Simulation.country_id == country_id,
            )
        )
        if simulation is None:
            msg = f"Report output references missing simulation #{simulation_id}"
            raise ValueError(msg)
        return simulation

    def _create_report_output(
        self,
        session: Session,
        country_id: str,
        simulation_1_id: int,
        simulation_2_id: int | None = None,
        year: str = "2025",
    ) -> ReportOutput:
        existing = self._find_existing_report_output(
            session, country_id, simulation_1_id, simulation_2_id, year
        )
        if existing is not None:
            return self._ensure_report_output_dual_write_state(
                session, existing.id, country_id
            )
        self._require_simulation(session, country_id, simulation_1_id)
        if simulation_2_id is not None:
            self._require_simulation(session, country_id, simulation_2_id)
        report_output = ReportOutput(
            country_id=country_id,
            simulation_1_id=simulation_1_id,
            simulation_2_id=simulation_2_id,
            api_version=get_report_output_cache_version(country_id),
            status="pending",
            year=year,
        )
        session.add(report_output)
        session.flush()
        return self._ensure_report_output_dual_write_state(
            session, report_output.id, country_id
        )

    def _get_report_output(
        self, session: Session, country_id: str, report_output_id: int
    ) -> ReportOutput | None:
        if type(report_output_id) is not int or report_output_id < 0:
            msg = (
                f"Invalid report output ID: {report_output_id}. "
                "Must be a positive integer."
            )
            raise InvalidReportOutputIdError(msg)
        return self._select_report_output(session, report_output_id, country_id)

    @staticmethod
    def _is_current_report_output(report_output: ReportOutput) -> bool:
        return report_output.api_version == get_report_output_cache_version(
            report_output.country_id
        )

    def _get_or_create_current_report_output(
        self, session: Session, report_output: ReportOutput
    ) -> ReportOutput:
        existing = self._find_existing_report_output(
            session,
            report_output.country_id,
            report_output.simulation_1_id,
            report_output.simulation_2_id,
            report_output.year,
        )
        if existing is not None:
            return self._ensure_report_output_dual_write_state(
                session, existing.id, report_output.country_id
            )
        return self._create_report_output(
            session,
            report_output.country_id,
            report_output.simulation_1_id,
            report_output.simulation_2_id,
            report_output.year,
        )

    def _lock_current_report_output(
        self, session: Session, report_output: ReportOutput
    ) -> ReportOutput:
        """Return the outdated report's current equivalent, locked and as stored.

        It is created if there is none. An existing one is read again with the
        lock, since another request may have stored its result after the search
        found it.
        """
        existing = self._find_existing_report_output(
            session,
            report_output.country_id,
            report_output.simulation_1_id,
            report_output.simulation_2_id,
            report_output.year,
        )
        if existing is None:
            return self._get_or_create_current_report_output(session, report_output)
        return session.scalars(
            select(ReportOutput)
            .where(ReportOutput.id == existing.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()

    @staticmethod
    def _has_household_simulation(
        session: Session, report_output: ReportOutput
    ) -> bool:
        """Return whether a simulation the report names is a household's.

        The simulations' own population types decide, since a report whose
        simulations fit no spec keeps the kind it had. One that is missing counts
        as a household's unless the report's kind is an economy one.
        """
        simulation_ids = {report_output.simulation_1_id, report_output.simulation_2_id}
        simulation_ids.discard(None)
        population_types = session.scalars(
            select(Simulation.population_type).where(Simulation.id.in_(simulation_ids))
        ).all()
        if not all(is_geography(value) for value in population_types):
            return True
        if len(population_types) == len(simulation_ids):
            return False
        return report_output.report_kind not in ECONOMY_REPORT_KINDS

    def _build_view(
        self,
        session: Session,
        report_output: ReportOutput,
        *,
        response_id: int | None = None,
    ) -> ReportOutputView:
        return ReportOutputView(
            report_output=report_output,
            display_run=self.report_run_service.select_display_run(
                session, report_output
            ),
            has_household_simulation=self._has_household_simulation(
                session, report_output
            ),
            response_id=response_id,
        )

    def create_or_reuse_report_output(
        self,
        country_id: str,
        simulation_1_id: int,
        simulation_2_id: int | None = None,
        year: str = "2025",
    ) -> ReportCreateResult:
        """Return the current report for these simulations and year, creating it if new.

        Raise ValueError if a referenced simulation does not exist in this country.
        """
        with self._sessions.begin() as session:
            existing = self._find_existing_report_output(
                session,
                country_id,
                simulation_1_id,
                simulation_2_id,
                year,
            )
            created = existing is None
            report_output = (
                self._create_report_output(
                    session,
                    country_id,
                    simulation_1_id,
                    simulation_2_id,
                    year,
                )
                if existing is None
                else self._ensure_report_output_dual_write_state(
                    session, existing.id, country_id
                )
            )
            return ReportCreateResult(
                view=self._build_view(session, report_output),
                created=created,
            )

    def resolve_report_output(
        self,
        country_id: str,
        report_output_id: int,
    ) -> ReportOutputView | None:
        """Return the report output to serve for a requested ID, or None if missing.

        A report stored under an outdated cache version is served as the current report
        for the same simulations and year (created if needed), with the requested ID
        kept as ``response_id``. Raise InvalidReportOutputIdError for an ID that is not
        a non-negative int.
        """
        if type(report_output_id) is not int or report_output_id < 0:
            msg = (
                f"Invalid report output ID: {report_output_id}. "
                "Must be a positive integer."
            )
            raise InvalidReportOutputIdError(msg)
        with self._sessions.begin() as session:
            requested = self._get_report_output(session, country_id, report_output_id)
            if requested is None:
                return None
            if self._is_current_report_output(requested):
                report_output = self._ensure_report_output_dual_write_state(
                    session, report_output_id, country_id
                )
                response_id = None
            else:
                report_output = self._get_or_create_current_report_output(
                    session, requested
                )
                response_id = report_output_id
            return self._build_view(
                session,
                report_output,
                response_id=response_id,
            )

    def update_report_output(
        self,
        country_id: str,
        report_id: int,
        status: str | None = None,
        output: dict | list | str | None = None,
        error_message: str | None = None,
    ) -> ReportUpdateResult | None:
        """Apply the given status, output or error message and sync the run history.

        An ID stored under an outdated cache version updates the current report for
        the same simulations and year, the one ``resolve_report_output`` serves for
        that ID, and the view keeps the outdated record's ID as ``response_id``.
        Otherwise a client that saves the result it was served under the old ID
        would update the outdated record, and the served report would stay pending.

        A report that is complete, has its output and has no active run keeps them:
        nothing is changed, its run history included, and the result says so.

        An economy report's output is always the API's own finished calculation:
        marking the report complete stores that and clears its error message, and
        an ``output`` given here is ignored.

        Return None when nothing was given that can be stored. Raise LookupError
        if the report does not exist, EconomyResultNotReadyError when completing an
        economy report whose calculation the API has not finished, and ValueError
        when marking a report running without an active run, completing a US economy
        report whose SPM provenance is invalid, or when a simulation the report
        needs no longer exists. Completing an economy report also raises what
        ``EconomyService.find_finished_economic_impact`` raises.
        """
        values = {
            key: value
            for key, value in {
                "status": status,
                "output": output,
                "error_message": error_message,
            }.items()
            if value is not None
        }
        if not values:
            return None
        if isinstance(values.get("output"), str):
            values["output"] = json.loads(values["output"])
        # Looked up before the report is locked, since it can call other services.
        own_output = (
            self._find_own_economy_output(country_id, report_id)
            if status == "complete"
            else None
        )
        with self._sessions.begin() as session:
            report_output = self._select_report_output(
                session, report_id, country_id, for_update=True
            )
            if report_output is None:
                msg = f"Report output #{report_id} not found"
                raise LookupError(msg)
            response_id = None
            if not self._is_current_report_output(report_output):
                response_id = report_output.id
                report_output = self._lock_current_report_output(session, report_output)
            changed = not has_final_result(report_output)
            if changed:
                if not self._has_household_simulation(session, report_output):
                    values = self._with_own_economy_output(values, own_output)
                if not values:
                    return None
                if response_id is not None:
                    self._ensure_report_output_dual_write_state(
                        session, report_output.id, country_id
                    )
                self._update_report_output(
                    session,
                    report_output,
                    values,
                    requested_status=status,
                )
            return ReportUpdateResult(
                view=self._build_view(session, report_output, response_id=response_id),
                changed=changed,
            )

    def _find_own_economy_output(self, country_id: str, report_id: int) -> dict | None:
        """Return the API's own finished result for an economy report, if it has one.

        Return None too for a report that is missing, has a household's simulation
        or already has its result: the update decides those once it holds the lock.
        """
        with self._sessions() as session:
            report_output = self._select_report_output(session, report_id, country_id)
            if report_output is None or self._has_household_simulation(
                session, report_output
            ):
                return None
            current = (
                report_output
                if self._is_current_report_output(report_output)
                else self._find_existing_report_output(
                    session,
                    country_id,
                    report_output.simulation_1_id,
                    report_output.simulation_2_id,
                    report_output.year,
                )
            )
            if current is not None and has_final_result(current):
                return None
            simulations = self._get_linked_simulations(
                session, report_output, bootstrap_dual_write_state=False
            )
            requests = list(economic_impact_requests(report_output, *simulations))
            year = report_output.year
        results = (
            self._finished_impacts.find_finished_economic_impact(request, year)
            for request in requests
        )
        return next((result for result in results if result is not None), None)

    @staticmethod
    def _with_own_economy_output(values: dict, own_output: dict | None) -> dict:
        """Return an economy report's update with the API's own output, or with none.

        Completing the report also clears its error message. Raise
        EconomyResultNotReadyError when the API has no finished result for that.
        """
        values = {key: value for key, value in values.items() if key != "output"}
        if values.get("status") != "complete":
            return values
        if own_output is None:
            raise EconomyResultNotReadyError
        return {**values, "output": own_output, "error_message": None}

    def _update_report_output(
        self,
        session: Session,
        report_output: ReportOutput,
        values: dict,
        *,
        requested_status: str | None,
    ) -> None:
        if requested_status == "running":
            runs = self._list_runs_descending(session, report_output.id)
            if not self._has_mutable_running_run(report_output, runs):
                msg = (
                    "Cannot mark report output running without an active pending "
                    "or running report run"
                )
                raise ValueError(msg)
        effective_status = values.get("status", report_output.status)
        effective_output = values.get("output", report_output.output)
        if (
            effective_status == "complete"
            and report_output.country_id == "us"
            and report_output.report_kind in ECONOMY_REPORT_KINDS
        ):
            try:
                values["output"] = _canonicalize_society_wide_spm_output(
                    effective_output,
                    expected_year=report_output.year,
                )
            except (ValueError, TypeError, KeyError) as error:
                msg = (
                    "Completed US economy report has invalid SPM provenance: "
                    f"{error_message(error)}"
                )
                raise ValueError(msg) from error
        for field, value in values.items():
            setattr(report_output, field, value)
        self._ensure_report_output_dual_write_state(
            session,
            report_output.id,
            report_output.country_id,
        )
