"""Saved reports on an old policy copy, and a stand-in simulation service.

``store_saved_reports`` stores reports on the old copy that the saved policies
of API v1 policy ``SAVED_AND_REPORTED`` share, as the simulation service
stores them: in a region whose own dataset they use, comparing current law
with the old copy. It stores the saved reports (``user_report_associations``)
that name them: two of one economy report and one of a budget window, which
have no run, one of a report with a run, and one of a report whose only run
failed.

``StandInSimulationService`` answers ``POST /reports/without-run`` as the
simulation service does: it finds the report it stored for the request's
definition, or stores one with its two simulations, and starts no run. It
records every request. ``use_stand_in_service`` gives the command's report
client the deployed settings, and sends its requests to the stand-in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import delete
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Dataset,
    Region,
    Report,
    Simulation,
    User,
    UserReportAssociation,
)
from policyengine_api.libs.simulation_reports_without_runs import (
    REPORTS_WITHOUT_RUN_PATH,
    SimulationServiceReportSubmitter,
)
from policyengine_api.libs.simulation_service_answers import (
    simulation_service_http_client,
)
from tests.integration.simulation_rows import add_row
from tests.integration.stored_report_rows import (
    CatalogRows,
    RunSettings,
    StoredReport,
    store_report,
    store_report_run,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pytest
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.stored_policy_rewrite_support import StoredCatalog

REGION_CODE = "uk"
BUDGET_WINDOW_SIZE = 3
RUN_VERSIONS = {"country_package_version": "2.2.2", "policyengine_version": "6.20.0"}
SIMULATION_URL = "https://simulation.example.test"
# The settings the command's report client reads, which each test sets anew.
CLIENT_SETTINGS = (
    "GATEWAY_AUTH_ISSUER",
    "GATEWAY_AUTH_AUDIENCE",
    "GATEWAY_AUTH_CLIENT_ID",
    "GATEWAY_AUTH_CLIENT_SECRET",
    "GATEWAY_AUTH_CLIENT_SECRET_RESOURCE",
    "GATEWAY_AUTH_REQUIRED",
    "SIM_ENTRYPOINT",
    "OLD_SIMULATION_GATEWAY_URL",
    "SIMULATION_ENTRYPOINT_URL",
)
# The server that created the team report.
TEAM_CLIENT_ID = "a-team-reports-server"


@dataclass
class StandInSimulationService:
    """The simulation service's ``POST /reports/without-run``, on the test database.

    ``requests`` holds each request's method, path and body. ``report_ids``
    holds the reports it stored, by their definition, and ``simulation_ids``
    their simulations. While ``unavailable`` it answers 503 and stores
    nothing.
    """

    owner_sessions: sessionmaker[Session]
    catalog: CatalogRows
    unavailable: bool = False
    requests: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    report_ids: dict[str, UUID] = field(default_factory=dict)
    simulation_ids: list[UUID] = field(default_factory=list)

    def answer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append((request.method, request.url.path, body))
        if self.unavailable:
            return httpx.Response(
                503,
                json={"code": "service_unavailable", "detail": "stand-in is down"},
            )
        assert request.url.path == REPORTS_WITHOUT_RUN_PATH
        assert body["region_code"] == REGION_CODE
        definition = json.dumps(body, sort_keys=True)
        if definition not in self.report_ids:
            with self.owner_sessions.begin() as session:
                self.report_ids[definition] = self._store_report(session, body)
        report_id = self.report_ids[definition]
        with self.owner_sessions() as session:
            report = session.get_one(Report, report_id)
            return httpx.Response(
                201,
                json={
                    "report_id": str(report_id),
                    "report_type": report.type,
                    "baseline_simulation_id": str(report.baseline_simulation_id),
                    "reform_simulation_id": str(report.reform_simulation_id),
                },
            )

    def _store_simulation(
        self, session: Session, side: dict[str, Any], year: int
    ) -> UUID:
        simulation_id = uuid4()
        add_row(
            session,
            Simulation,
            id=simulation_id,
            simulation_type="economy",
            dataset_id=self.catalog.dataset_id,
            policy_id=side["policy_id"],
            dynamic_id=side["dynamic_id"],
            tax_benefit_model_version_id=self.catalog.version_id,
            region_id=self.catalog.region_id,
            year=year,
        )
        self.simulation_ids.append(simulation_id)
        return simulation_id

    def _store_report(self, session: Session, body: dict[str, Any]) -> UUID:
        report_id = uuid4()
        add_row(
            session,
            Report,
            id=report_id,
            country=body["country"],
            type=body["report_type"],
            tax_benefit_model_id=self.catalog.model_id,
            policy_id=body["reform"]["policy_id"],
            baseline_simulation_id=self._store_simulation(
                session, body["baseline"], body["year"]
            ),
            reform_simulation_id=self._store_simulation(
                session, body["reform"], body["year"]
            ),
            dataset_id=self.catalog.dataset_id,
            region_id=self.catalog.region_id,
            year=body["year"],
            budget_window_size=body.get("budget_window_size"),
            inputs={},
        )
        return report_id

    @property
    def stored_report_ids(self) -> set[UUID]:
        return set(self.report_ids.values())


def use_stand_in_service(
    monkeypatch: pytest.MonkeyPatch, service: StandInSimulationService
) -> None:
    """Give the report client the deployed settings, and the stand-in's answers.

    The command builds the client from the settings, as it does when
    deployed; only the transport it sends requests on is the stand-in's.
    """
    for name in CLIENT_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIM_ENTRYPOINT", "cloud_run_simulation_entrypoint")
    monkeypatch.setenv("SIMULATION_ENTRYPOINT_URL", f"{SIMULATION_URL}/")

    def from_environment(
        cls: type[SimulationServiceReportSubmitter],
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> SimulationServiceReportSubmitter:
        assert transport is None
        return cls(
            simulation_service_http_client(
                transport=httpx.MockTransport(service.answer)
            )
        )

    monkeypatch.setattr(
        SimulationServiceReportSubmitter,
        "from_environment",
        classmethod(from_environment),
    )


@dataclass(frozen=True)
class SavedReportRows:
    """The reports on the old copy, and the saved reports that name them, by ID.

    ``economy`` and ``budget_window`` have no run. ``calculated`` has a run
    that succeeded, ``calculated_run_id``, and ``failed`` one that failed.
    """

    service: StandInSimulationService
    economy: StoredReport
    budget_window: StoredReport
    calculated: StoredReport
    failed: StoredReport
    calculated_run_id: UUID
    economy_saved: UUID
    team_saved: UUID
    budget_window_saved: UUID
    calculated_saved: UUID
    failed_saved: UUID

    @property
    def without_runs(self) -> list[UUID]:
        """The saved reports whose report has no run."""
        return [self.economy_saved, self.team_saved, self.budget_window_saved]


def _add_saved_report(session: Session, report_id: UUID, **columns: object) -> UUID:
    """Store a saved report of the report, a new user's unless a team's."""
    saved_id = uuid4()
    if "created_by_client_id" not in columns:
        user_id = uuid4()
        add_row(session, User, id=user_id, primary_country="uk")
        columns["user_id"] = user_id
    add_row(
        session,
        UserReportAssociation,
        id=saved_id,
        report_id=report_id,
        country_id="uk",
        **columns,
    )
    return saved_id


def _store_catalog_rows(
    session: Session, catalog: StoredCatalog, policy_id: UUID
) -> CatalogRows:
    rows = CatalogRows(
        country="uk",
        model_id=catalog.model_id,
        version_id=catalog.version_id,
        dataset_id=uuid4(),
        region_id=uuid4(),
        policy_id=policy_id,
        created_model=False,
    )
    add_row(
        session,
        Dataset,
        id=rows.dataset_id,
        name="saved_reports_frs_2023_24",
        year=2026,
        is_output_dataset=False,
        tax_benefit_model_version_id=catalog.version_id,
    )
    add_row(
        session,
        Region,
        id=rows.region_id,
        code=REGION_CODE,
        label="United Kingdom",
        region_type="national",
        requires_filter=False,
        tax_benefit_model_version_id=catalog.version_id,
        default_dataset_id=rows.dataset_id,
    )
    return rows


def _remove_rows(session: Session, catalog: CatalogRows) -> None:
    """Delete the saved reports, then the reports, simulations and region."""
    session.execute(
        delete(UserReportAssociation).where(
            col(UserReportAssociation.country_id) == "uk"
        )
    )
    session.execute(delete(Report).where(col(Report.region_id) == catalog.region_id))
    session.execute(
        delete(Simulation).where(col(Simulation.region_id) == catalog.region_id)
    )
    session.execute(delete(Region).where(col(Region.id) == catalog.region_id))
    session.execute(delete(Dataset).where(col(Dataset.id) == catalog.dataset_id))


def store_saved_reports(
    monkeypatch: pytest.MonkeyPatch,
    owner_sessions: sessionmaker[Session],
    catalog: StoredCatalog,
    old_policy_id: UUID,
) -> Iterator[SavedReportRows]:
    """Store the reports and saved reports above, and use the stand-in service.

    Delete them, and what the stand-in stored, afterwards.
    """
    with owner_sessions.begin() as session:
        catalog_rows = _store_catalog_rows(session, catalog, old_policy_id)
        economy = store_report(session, catalog_rows)
        budget_window = store_report(
            session, catalog_rows, budget_window_size=BUDGET_WINDOW_SIZE
        )
        calculated = store_report(session, catalog_rows)
        failed = store_report(session, catalog_rows)
        calculated_run_id = store_report_run(
            session, catalog_rows, calculated, RunSettings(versions=RUN_VERSIONS)
        ).report_run_id
        store_report_run(
            session,
            catalog_rows,
            failed,
            RunSettings(
                versions=RUN_VERSIONS, status="failed", error_message="it broke"
            ),
        )
        session.flush()
        rows = SavedReportRows(
            service=StandInSimulationService(owner_sessions, catalog_rows),
            economy=economy,
            budget_window=budget_window,
            calculated=calculated,
            failed=failed,
            calculated_run_id=calculated_run_id,
            economy_saved=_add_saved_report(
                session,
                economy.report_id,
                name="Higher main rate",
                description="What the higher main rate raises",
                provisions=[{"path": "gov.example", "growth": {"rate": 0.02}}],
                owner_chooses_run=True,
                show_households=True,
            ),
            team_saved=_add_saved_report(
                session,
                economy.report_id,
                created_by_client_id=TEAM_CLIENT_ID,
                name="Team report",
            ),
            budget_window_saved=_add_saved_report(
                session,
                budget_window.report_id,
                name="Ten years",
                budget_window_years=BUDGET_WINDOW_SIZE,
            ),
            calculated_saved=_add_saved_report(
                session,
                calculated.report_id,
                current_report_run_id=calculated_run_id,
            ),
            failed_saved=_add_saved_report(session, failed.report_id),
        )
    use_stand_in_service(monkeypatch, rows.service)
    try:
        yield rows
    finally:
        with owner_sessions.begin() as session:
            _remove_rows(session, catalog_rows)
