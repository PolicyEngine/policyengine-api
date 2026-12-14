"""v1 report outputs, with every write mirrored into the report's run history."""

import json
from dataclasses import asdict, dataclass
from typing import cast

from sqlalchemy import null, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from policyengine_api.constants import get_report_output_cache_version
from policyengine_api.data.orm import get_v1_session_factory
from policyengine_api.data.v1_models import ReportOutput, ReportOutputRun, Simulation
from policyengine_api.json_types import JSONObject, JSONValue
from policyengine_api.runtime_cache.result_verification import (
    CalculationRuntime,
    evidence_matches,
    result_digest,
    verified_result,
)
from policyengine_api.services.final_results import (
    apply_result_values,
    changes_stored_result,
    store_output_verification,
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
from policyengine_api.services.simulation_service import SimulationService
from policyengine_api.spm import (
    SPMComparisonProvenance,
    error_message,
)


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
        msg = "Completed US economy output must be an object with SPM provenance"
        raise TypeError(msg)
    typed_output = cast("JSONObject", output)
    if output.get("kind") != "budgetWindow":
        return _canonicalize_annual_spm_output(
            typed_output,
            expected_year=expected_year,
        )

    annual_impacts = output.get("annualImpacts")
    if not isinstance(annual_impacts, list) or not annual_impacts:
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


class ReportOutputAlreadyCompleteError(Exception):
    """Raised when an update would change the result of a complete report output."""


@dataclass(frozen=True)
class ReportOutputView:
    """A report output as served: the record, the run to display and the ID to report.

    ``response_id`` is the requested ID when an outdated report was redirected to its
    current equivalent; None means the record's own ID is reported.
    """

    report_output: ReportOutput
    display_run: ReportOutputRun | None
    response_id: int | None = None


@dataclass(frozen=True)
class ReportCreateResult:
    """A report output view and whether this call created the report."""

    view: ReportOutputView
    created: bool


class ReportOutputService(ReportOutputRunHistoryMixin):
    """Report-output orchestration with service-owned transactions."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        """Use this session factory for reports and simulations, or the v1 one."""
        self._injected_session_factory = session_factory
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
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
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
            .limit(1)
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
        year: str | None = "2025",
    ) -> tuple[ReportOutput, bool]:
        """Insert this generation's report or lock the same concurrent insertion."""
        self._require_simulation(session, country_id, simulation_1_id)
        if simulation_2_id is not None:
            self._require_simulation(session, country_id, simulation_2_id)

        generation = get_report_output_cache_version(country_id)
        creation_key = result_digest(
            [
                country_id,
                int(simulation_1_id),
                int(simulation_2_id) if simulation_2_id is not None else None,
                year,
                generation,
            ]
        )
        if creation_key is None:
            msg = "Report identity could not be encoded"
            raise ValueError(msg)
        report = ReportOutput(
            country_id=country_id,
            simulation_1_id=simulation_1_id,
            simulation_2_id=simulation_2_id,
            creation_key=creation_key,
            api_version=generation,
            status="pending",
            # An alias of a historical NULL year stays in that same identity.
            year=year if year is not None else null(),
        )
        try:
            with session.begin_nested():
                session.add(report)
                session.flush()
        except IntegrityError:
            # Use a locking read: MySQL's earlier snapshot may predate the
            # competing commit, which the unique insert waited for.
            existing = session.scalar(
                select(ReportOutput)
                .where(ReportOutput.creation_key == creation_key)
                .with_for_update()
            )
            if existing is None:
                raise
            return existing, False
        return report, True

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
        self, session: Session, report_output: ReportOutput, *, for_update: bool = False
    ) -> ReportOutput:
        existing = self._find_existing_report_output(
            session,
            report_output.country_id,
            report_output.simulation_1_id,
            report_output.simulation_2_id,
            report_output.year,
        )
        if existing is None:
            existing, _ = self._create_report_output(
                session,
                report_output.country_id,
                report_output.simulation_1_id,
                report_output.simulation_2_id,
                report_output.year,
            )
        if for_update:
            # Refresh and lock by primary key without synchronizing run history
            # before the finality check.
            session.refresh(existing, with_for_update=True)
            return existing
        return self._ensure_report_output_dual_write_state(
            session, existing.id, report_output.country_id
        )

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
                session, report_output, for_update=True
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
                session, country_id, simulation_1_id, simulation_2_id, year
            )
            if existing is None:
                existing, created = self._create_report_output(
                    session, country_id, simulation_1_id, simulation_2_id, year
                )
            else:
                created = False
            report_output = self._ensure_report_output_dual_write_state(
                session, existing.id, country_id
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

    @staticmethod
    def _update_values(
        status: str | None,
        output: dict | list | str | None,
        error_message: str | None,
    ) -> dict:
        """Return the fields an update sets, with output decoded.

        Null fields, and output that decodes to null, set nothing. Raise ValueError
        for a completion without output.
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
        if isinstance(values.get("output"), str):
            values["output"] = json.loads(values["output"])
            if values["output"] is None:
                del values["output"]
        if values.get("status") == "complete" and "output" not in values:
            msg = "output is required when status is 'complete'"
            raise ValueError(msg)
        return values

    def update_report_output(
        self,
        country_id: str,
        report_id: int,
        status: str | None = None,
        output: dict | list | str | None = None,
        error_message: str | None = None,
    ) -> ReportOutputView | None:
        """Apply the given status, output or error message and sync the run history.

        An ID stored under an outdated cache version updates the current report for
        the same simulations and year, the one ``resolve_report_output`` serves for
        that ID, and the view keeps the outdated record's ID as ``response_id``.
        Otherwise a client that saves the result it was served under the old ID
        would update the outdated record, and the served report would stay pending.

        A final result can only be repeated. A conflicting update raises
        ReportOutputAlreadyCompleteError.

        Return None when nothing was given. Raise LookupError if the report does not
        exist. Raise ValueError for an invalid completion, a running status
        without an active run or a missing simulation on an outdated row.
        """
        values = self._update_values(status, output, error_message)
        if not values:
            return None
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
                report_output = self._get_or_create_current_report_output(
                    session, report_output, for_update=True
                )
            self._update_report_output(
                session,
                report_output,
                values,
                requested_status=status,
            )
            return self._build_view(session, report_output, response_id=response_id)

    def _requires_finality_check(
        self, session: Session, report_output: ReportOutput
    ) -> bool:
        """Check completed output unless a server-started rerun is active.

        Once this applies, a conflicting update must qualify as a repair before
        it can replace the stored result.
        """
        if report_output.status != "complete":
            return False
        evidence = verified_result(
            report_output.output, report_output.output_verification
        )
        if (
            evidence is None
            or evidence["report_cache_version"] != report_output.api_version
        ):
            return False
        return not self._has_active_rerun(session, report_output)

    def _canonicalize_completed_output(
        self, session: Session, report_output: ReportOutput, values: dict
    ) -> None:
        """Replace a completed US economy output in ``values`` with its canonical form.

        Raise ValueError when its SPM provenance is invalid.
        """
        if values.get("status", report_output.status) != "complete":
            return
        if report_output.country_id != "us":
            return

        report_kind = report_output.report_kind
        if report_kind is None:
            try:
                linked = self._get_linked_simulations(
                    session, report_output, bootstrap_dual_write_state=False
                )
                report_kind = self.report_spec_service.infer_report_kind(*linked)
            except ValueError:
                # Historical reports may no longer have resolvable inputs.
                return
        if report_kind not in ECONOMY_REPORT_KINDS:
            return

        try:
            values["output"] = _canonicalize_society_wide_spm_output(
                values.get("output", report_output.output),
                expected_year=report_output.year,
            )
        except (ValueError, TypeError, KeyError) as error:
            msg = (
                "Completed US economy report has invalid SPM provenance: "
                f"{error_message(error)}"
            )
            raise ValueError(msg) from error

    def _can_repair_completed_output(
        self, session: Session, report_output: ReportOutput, values: dict
    ) -> bool:
        """Allow a replacement completion when the stored output fails validation."""
        if "output" not in values or values.get("status", "complete") != "complete":
            return False

        try:
            self._canonicalize_completed_output(session, report_output, {})
        except ValueError:
            return True
        return False

    def _require_unchanged_final_result(
        self, session: Session, report_output: ReportOutput, values: dict
    ) -> None:
        proposed = dict(values)
        if "output" in proposed:
            self._canonicalize_completed_output(session, report_output, proposed)
        if changes_stored_result(report_output, proposed):
            msg = (
                f"Report #{report_output.id} is complete; its result cannot be changed"
            )
            raise ReportOutputAlreadyCompleteError(msg)

    def _verify_household_report(
        self, session: Session, report_output: ReportOutput
    ) -> dict[str, str] | None:
        """Verify the report as exactly the outputs of its linked simulations."""
        output = report_output.output
        if report_output.status != "complete" or not isinstance(output, dict):
            return None
        try:
            linked = self._get_linked_simulations(
                session, report_output, bootstrap_dual_write_state=False
            )
        except ValueError:
            return None
        simulations = {str(sim.id): sim for sim in linked if sim is not None}
        if output.keys() != simulations.keys():
            return None

        versions = set()
        for simulation_id, simulation in simulations.items():
            evidence = self.simulation_service.final_output_verification(simulation)
            if (
                simulation.population_type != "household"
                or evidence is None
                or evidence["report_cache_version"] != report_output.api_version
                or not evidence_matches(output[simulation_id], evidence)
            ):
                return None
            versions.add(CalculationRuntime.from_evidence(evidence))

        digest = result_digest(output)
        if digest is None or len(versions) != 1:
            return None
        return {"digest": digest, **asdict(versions.pop())}

    def _update_report_output(
        self,
        session: Session,
        report_output: ReportOutput,
        values: dict,
        *,
        requested_status: str | None,
    ) -> None:
        if self._requires_finality_check(session, report_output):
            if not changes_stored_result(report_output, values):
                return
            if not self._can_repair_completed_output(session, report_output, values):
                self._require_unchanged_final_result(session, report_output, values)
                return
        if requested_status == "running":
            runs = self._list_runs_descending(session, report_output.id)
            if not self._has_mutable_running_run(report_output, runs):
                msg = (
                    "Cannot mark report output running without an active pending "
                    "or running report run"
                )
                raise ValueError(msg)
        self._canonicalize_completed_output(session, report_output, values)
        apply_result_values(report_output, values)
        evidence = self._verify_household_report(session, report_output)
        store_output_verification(session, report_output, evidence)
        self._ensure_report_output_dual_write_state(
            session,
            report_output.id,
            report_output.country_id,
            applying_patch=True,
        )
