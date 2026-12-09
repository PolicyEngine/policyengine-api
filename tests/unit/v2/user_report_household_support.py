"""Stand-ins for the link tests: household documents and the simulation service.

``StoringHouseholdReportCreator`` takes the place of ``V2StoredReportService``
where linking a household creates its household report: it stores the
report, its two simulations and their pending runs as the simulation service
would, and reads the report back through a real ``V2StoredReportService``.
Identical requests join one report and run, as the simulation service's do.
The SQLite tests and the PostgreSQL integration tests share it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from policyengine_api.data.v2.models import (
    Household,
    HouseholdRunVariables,
    Report,
    ReportRun,
    Simulation,
    SimulationRun,
    SimulationType,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.simulation_service.types import (
        HouseholdPolicyChoice,
        HouseholdReportCreationInput,
    )
    from policyengine_api.services.v2.stored_reports.services import (
        V2StoredReportService,
    )
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead

# The package versions the stand-in's runs name.
RUN_VERSIONS = {"country_package_version": "1.5.0", "policyengine_version": "4.2.0"}
US_MEMBERSHIPS = {
    "household": "household-1",
    "family": "family-1",
    "tax_unit": "tax-unit-1",
    "spm_unit": "spm-unit-1",
    "marital_unit": "marital-unit-1",
}


def us_household_document(
    person_values: dict[str, Any], *, source_name: str = "you"
) -> dict[str, Any]:
    """Return a US household document of one person, with these values.

    ``source_name`` makes the document, and so its content hash, the test's own.
    """
    document: dict[str, Any] = {
        "people": [
            {
                "id": "person-1",
                "source_name": source_name,
                "values": person_values,
                "memberships": US_MEMBERSHIPS,
            }
        ]
    }
    for collection, identifier in US_MEMBERSHIPS.items():
        document[collection] = [{"id": identifier, "values": {}}]
    return document


@dataclass
class StoringHouseholdReportCreator:
    """Create household reports as the simulation service would, and read them back.

    ``store_sessions`` writes what the simulation service writes (the
    database owner's sessions on PostgreSQL); ``reads`` reads the report
    back. ``requests`` records each request and its requester.
    ``report_ids`` and ``simulation_ids`` are the rows stored, for cleanup.
    ``before_answering`` runs once, after the next request's rows are
    stored and before it is answered, as another request could.
    """

    store_sessions: sessionmaker[Session]
    reads: V2StoredReportService
    model_id: UUID
    version_id: UUID
    requests: list[tuple[HouseholdReportCreationInput, AccountPrincipal | None]] = (
        field(default_factory=list)
    )
    report_ids: list[UUID] = field(default_factory=list)
    simulation_ids: list[UUID] = field(default_factory=list)
    before_answering: list[Callable[[], None]] = field(default_factory=list)
    _stored: dict[str, tuple[UUID, UUID]] = field(default_factory=dict)

    def create_report(
        self,
        report_input: HouseholdReportCreationInput,
        *,
        requester: AccountPrincipal | None = None,
    ) -> StoredReportRead:
        """Store the household report, or join the identical one, and read it."""
        self.requests.append((report_input, requester))
        request_key = report_input.model_dump_json(exclude={"label", "description"})
        if request_key not in self._stored:
            self._stored[request_key] = self._store(report_input)
        report_id, run_id = self._stored[request_key]
        while self.before_answering:
            self.before_answering.pop(0)()
        return self.reads.get_report(
            country_id=report_input.country_id, report_id=report_id, run_id=run_id
        )

    def store_run(self, report_id: UUID) -> UUID:
        """Store another pending run of a household report this stand-in stored."""
        with self.store_sessions.begin() as session:
            report = session.get(Report, report_id)
            assert report is not None
            assert report.baseline_simulation_id is not None
            baseline_run = self._store_simulation_run(
                session, report.baseline_simulation_id, report.year
            )
            reform_run = (
                None
                if report.reform_simulation_id is None
                else self._store_simulation_run(
                    session, report.reform_simulation_id, report.year
                )
            )
            return self._store_report_run(session, report_id, baseline_run, reform_run)

    def _store(self, report_input: HouseholdReportCreationInput) -> tuple[UUID, UUID]:
        with self.store_sessions.begin() as session:
            household = session.get(Household, report_input.household_id)
            assert household is not None
            year = household.default_year
            baseline_id, baseline_run = self._store_side(
                session, report_input, report_input.baseline, year
            )
            reform_id = reform_run = None
            if report_input.reform is not None:
                reform_id, reform_run = self._store_side(
                    session, report_input, report_input.reform, year
                )
            report = Report(
                country=report_input.country_id,
                type="household",
                tax_benefit_model_id=self.model_id,
                policy_id=(
                    None
                    if report_input.reform is None
                    else report_input.reform.policy_id
                ),
                baseline_simulation_id=baseline_id,
                reform_simulation_id=reform_id,
                household_id=report_input.household_id,
                year=year,
                inputs={},
            )
            session.add(report)
            session.flush()
            self.report_ids.append(report.id)
            run_id = self._store_report_run(
                session, report.id, baseline_run, reform_run
            )
            return report.id, run_id

    def _store_side(
        self,
        session: Session,
        report_input: HouseholdReportCreationInput,
        side: HouseholdPolicyChoice,
        year: int | None,
    ) -> tuple[UUID, UUID]:
        """Store one side's household simulation and its run; return both IDs."""
        simulation = Simulation(
            simulation_type=SimulationType.HOUSEHOLD,
            household_id=report_input.household_id,
            policy_id=side.policy_id,
            dynamic_id=side.dynamic_id,
            tax_benefit_model_version_id=self.version_id,
            year=year,
        )
        session.add(simulation)
        session.flush()
        self.simulation_ids.append(simulation.id)
        run_id = self._store_simulation_run(session, simulation.id, year)
        if report_input.variables is not None:
            session.add(
                HouseholdRunVariables(
                    simulation_run_id=run_id,
                    simulation_id=simulation.id,
                    variables=sorted(set(report_input.variables)),
                )
            )
            session.flush()
        return simulation.id, run_id

    def _store_simulation_run(
        self, session: Session, simulation_id: UUID, year: int | None
    ) -> UUID:
        assert year is not None
        run = SimulationRun(
            simulation_id=simulation_id,
            year=year,
            tax_benefit_model_version_id=self.version_id,
            forced=True,
            **RUN_VERSIONS,
        )
        session.add(run)
        session.flush()
        return run.id

    def _store_report_run(
        self,
        session: Session,
        report_id: UUID,
        baseline_run_id: UUID,
        reform_run_id: UUID | None,
    ) -> UUID:
        run = ReportRun(
            report_id=report_id,
            baseline_simulation_run_id=baseline_run_id,
            reform_simulation_run_id=reform_run_id,
            forced=True,
            **RUN_VERSIONS,
        )
        session.add(run)
        session.flush()
        return run.id
