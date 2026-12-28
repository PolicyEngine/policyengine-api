"""Canonical SQLModel tables linking v2 users to their saved records and requests.

Every saved-item association names its target through a nullable v2
reference, a nullable country-scoped v1 (legacy) reference, or both; a
database check requires at least one. A saved dynamic names its v2 dynamic
alone, since v1 has no dynamics, and so does a user's record of a report run
they asked for.

The simulation and report associations still carry the pre-Stage 12A
``country`` and ``label`` columns. Nothing reads or writes them; they stay
nullable only so the previous Public API revision, whose models still map
them, can load these rows during a deploy or rollback. A later revision drops
them once that revision can no longer be deployed.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional
from uuid import UUID

import sqlalchemy as sa
from sqlmodel import Field, Relationship

from policyengine_api.data.v2.models.base import (
    IdentifiedModel,
    TimestampedModel,
    enum_type,
)
from policyengine_api.data.v2.models.households import Household
from policyengine_api.data.v2.models.policies import Dynamic, Policy
from policyengine_api.data.v2.models.reports import ReportRunTrigger
from policyengine_api.data.v2.models.users import User
from policyengine_api.utils.budget_window import BUDGET_WINDOW_MAX_YEARS

if TYPE_CHECKING:
    from policyengine_api.data.v2.models.policy_mappings import (
        LegacyUserPolicyMapping,
    )


USER_POLICY_BASELINES = ("current-law", "current-policy")


def _jsonb_type() -> sa.types.TypeEngine[Any]:
    # Typed JSON storage is one of the reviewed direct-SQLAlchemy exceptions.
    return sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")


class UserHouseholdAssociation(TimestampedModel, table=True):
    """A user's saved, named link to a v2 or v1 household in the same country.

    Deleted with the user; a household that users have saved cannot be deleted.

    The unique ``(id, user_id, country_id)`` is what a
    ``user_report_user_households`` row's key to its user-household
    association refers to (``UserReportUserHousehold``), so the row and the
    association have one owner and one country.

    ``archived`` says whether the owner took the household out of their lists
    in app v3; the row, its ID and its links to other rows stay, among them
    its links to society-wide user-report associations. Only its owner sets
    it, with ``PATCH``, and every association starts false.
    """

    __tablename__ = "user_household_associations"
    __table_args__ = (
        sa.UniqueConstraint(
            "id",
            "country_id",
            name="uq_user_household_associations_id_country",
        ),
        sa.UniqueConstraint(
            "id",
            "user_id",
            "country_id",
            name="uq_user_household_associations_id_user_country",
        ),
        sa.CheckConstraint(
            "household_id IS NOT NULL OR legacy_household_id IS NOT NULL",
            name="ck_user_household_associations_household_ref",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "country_id"],
            ["households.id", "households.country_id"],
            name="fk_user_household_associations_household_country",
            ondelete="RESTRICT",
        ),
        sa.Index(
            "ix_user_households_country_user_created_id",
            "country_id",
            "user_id",
            "created_at",
            "id",
        ),
        sa.Index(
            "ix_user_households_country_household",
            "country_id",
            "household_id",
        ),
        sa.Index(
            "ix_user_households_country_legacy_household",
            "country_id",
            "legacy_household_id",
        ),
    )

    user_id: UUID = Field(
        foreign_key="users.id",
        ondelete="CASCADE",
        index=True,
    )
    household_id: UUID | None = Field(default=None, index=True)
    legacy_household_id: int | None = Field(default=None, sa_type=sa.BigInteger)
    country_id: str = Field(
        max_length=2,
        foreign_key="countries.id",
        ondelete="RESTRICT",
    )
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, sa_type=sa.Text)
    # Whether the owner archived it; see the class docstring.
    archived: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )

    user: User = Relationship(back_populates="household_associations")
    household: Household | None = Relationship(back_populates="user_associations")


class UserPolicy(TimestampedModel, table=True):
    """A user's saved, named link to a v2 or v1 policy in the same country.

    Deleted with the user, together with any v1 mapping it was mirrored from; a
    policy that users have saved cannot be deleted.

    ``archived`` says whether the owner took the reform out of their lists in
    app v3; the row, its ID and its links to other rows stay, and the
    user-report associations naming it keep their own ``archived``. Only its
    owner sets it, with ``PATCH``, and every association starts false.
    """

    __tablename__ = "user_policies"
    __table_args__ = (
        sa.UniqueConstraint(
            "id",
            "country_id",
            name="uq_user_policies_id_country",
        ),
        sa.CheckConstraint(
            "policy_id IS NOT NULL OR legacy_policy_id IS NOT NULL",
            name="ck_user_policies_policy_ref",
        ),
        sa.CheckConstraint(
            "baseline IS NULL OR baseline IN ('current-law', 'current-policy')",
            name="ck_user_policies_baseline",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id", "country_id"],
            ["policies.id", "policies.country_id"],
            name="fk_user_policies_policy_country",
            ondelete="RESTRICT",
        ),
        sa.Index(
            "ix_user_policies_country_user_created_id",
            "country_id",
            "user_id",
            "created_at",
            "id",
        ),
        sa.Index(
            "ix_user_policies_country_policy",
            "country_id",
            "policy_id",
        ),
        sa.Index(
            "ix_user_policies_country_legacy_policy",
            "country_id",
            "legacy_policy_id",
        ),
    )

    user_id: UUID = Field(
        foreign_key="users.id",
        ondelete="CASCADE",
        index=True,
    )
    policy_id: UUID | None = Field(default=None, index=True)
    legacy_policy_id: int | None = Field(default=None, sa_type=sa.BigInteger)
    country_id: str = Field(
        max_length=2,
        foreign_key="countries.id",
        ondelete="RESTRICT",
    )
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, sa_type=sa.Text)
    baseline: str | None = Field(default=None, max_length=16)
    provenance: dict[str, Any] | None = Field(default=None, sa_type=_jsonb_type())
    # Whether the owner archived it; see the class docstring.
    archived: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )

    user: User = Relationship(back_populates="policy_associations")
    policy: Policy | None = Relationship(back_populates="user_associations")
    legacy_mapping: Optional["LegacyUserPolicyMapping"] = Relationship(
        back_populates="association",
        cascade_delete=True,
    )


class UserDynamic(TimestampedModel, table=True):
    """A user's saved, named link to a dynamic in the same country.

    Built like ``user_policies`` without its v1 reference: a dynamic holds a
    report's model assumptions with no name, and a user's saved dynamic names
    it. Deleted with the user; a dynamic that users have saved cannot be
    deleted.

    ``archived`` says whether the owner took the dynamic out of their lists in
    app v3; the row and its ID stay. Only its owner sets it, with ``PATCH``,
    and every association starts false.
    """

    __tablename__ = "user_dynamics"
    __table_args__ = (
        sa.UniqueConstraint(
            "id",
            "country_id",
            name="uq_user_dynamics_id_country",
        ),
        sa.ForeignKeyConstraint(
            ["dynamic_id", "country_id"],
            ["dynamics.id", "dynamics.country_id"],
            name="fk_user_dynamics_dynamic_country",
            ondelete="RESTRICT",
        ),
        sa.Index(
            "ix_user_dynamics_country_user_created_id",
            "country_id",
            "user_id",
            "created_at",
            "id",
        ),
        # Also serves the key's check when a dynamic is deleted.
        sa.Index(
            "ix_user_dynamics_country_dynamic",
            "country_id",
            "dynamic_id",
        ),
    )

    user_id: UUID = Field(
        foreign_key="users.id",
        ondelete="CASCADE",
        index=True,
    )
    dynamic_id: UUID
    country_id: str = Field(
        max_length=2,
        foreign_key="countries.id",
        ondelete="RESTRICT",
    )
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, sa_type=sa.Text)
    # Whether the owner archived it; see the class docstring.
    archived: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )

    user: User = Relationship(back_populates="dynamic_associations")
    dynamic: Dynamic = Relationship(back_populates="user_associations")


class UserSimulationAssociation(TimestampedModel, table=True):
    """A user's saved simulation, named by its v2 or v1 simulation or both.

    ``simulation_id`` is a foreign key to ``simulations`` with ``RESTRICT``,
    although the simulation service writes that table: the database refuses
    a saved simulation that names a missing simulation, and a simulation a
    saved one names can't be deleted.
    """

    __tablename__ = "user_simulation_associations"
    __table_args__ = (
        sa.UniqueConstraint(
            "id",
            "country_id",
            name="uq_user_simulation_associations_id_country",
        ),
        sa.CheckConstraint(
            "simulation_id IS NOT NULL OR legacy_simulation_id IS NOT NULL",
            name="ck_user_simulation_associations_simulation_ref",
        ),
        sa.Index(
            "ix_user_simulations_country_user_created_id",
            "country_id",
            "user_id",
            "created_at",
            "id",
        ),
        sa.Index(
            "ix_user_simulations_country_legacy_simulation",
            "country_id",
            "legacy_simulation_id",
        ),
    )

    user_id: UUID = Field(
        foreign_key="users.id",
        ondelete="CASCADE",
        index=True,
    )
    simulation_id: UUID | None = Field(
        default=None,
        foreign_key="simulations.id",
        ondelete="RESTRICT",
        index=True,
    )
    legacy_simulation_id: int | None = Field(default=None, sa_type=sa.BigInteger)
    country_id: str = Field(
        max_length=2,
        foreign_key="countries.id",
        ondelete="RESTRICT",
    )
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, sa_type=sa.Text)
    # Retired; see the module docstring.
    country: str | None = Field(default=None, max_length=16)
    label: str | None = Field(default=None, max_length=255)

    user: User = Relationship(back_populates="simulation_associations")


class UserReportAssociation(TimestampedModel, table=True):
    """A user's saved report, named by its v2 or v1 report or both.

    ``report_id`` is a foreign key to ``reports`` with ``RESTRICT``, although
    the simulation service writes that table: the database refuses a saved
    report that names a missing report, and a report a saved one names can't
    be deleted. ``legacy_report_id`` is the requested v1 report output
    identifier. The optional ``user_policy_id`` links a v3 report to the same
    owner's saved reform and is cleared when that reform is deleted. A saved
    report an author published (``published_reports``) can't be repointed
    to another report, and deleting it deletes the published page.

    A saved report names the run of its report its page shows: a report run of
    an economy or household report (``current_report_run_id``), or a budget
    window's budget-window run (``current_budget_window_run_id``), never both,
    and either only with ``report_id``. Each is a foreign key together with
    ``report_id``, so the run must be one of that report's, with ``RESTRICT``,
    so a run a saved report shows can't be deleted. The keys check the run's
    report, not its kind: a budget window's years are report runs of the
    window, so only API v2's write check refuses one as its current run. Both
    are null for a saved report with no current run yet.

    The unique ``(id, user_id, country_id)`` is what a
    ``user_report_user_households`` row's key to its user-report association
    refers to (``UserReportUserHousehold``), so the row and the association
    have one owner and one country.

    A team report, which PolicyEngine's servers set up for the team to share,
    has no user (``user_id`` null) and records the Auth0 client ID of the
    server that created it (``created_by_client_id``); every row has exactly
    one of the two. A server whose token carries the team-report permission
    creates one, and only the server that created it reads (through the
    team-report routes), changes or deletes it; no user's listing holds it,
    and anyone holding its ID reads it as any shared report. No
    ``user_report_user_households`` row names a team report: the row's
    ``user_id`` is required, and its key to this table needs a row with that
    user.

    ``owner_chooses_run`` says that the association's runs change only when
    its owner chooses: app v3 doesn't re-run it by itself, and its owner
    chooses the run its link shows. API v1 sets it when the association is
    created, true for an author's or admin's association, a team report, or a
    copy of an association where it is true, and never changes it after.
    ``copied_from_user_report_id`` names the user-report association a copy
    was made from, which was in the same country and named the same report
    when the copy was made (either may be changed later); deleting that
    association sets it to null and leaves the copy's flag.

    ``show_households`` says whether anyone but the owner sees the
    association's households (its ``user_report_user_households`` rows) at
    its link: ``GET /v2/shared-reports/{id}`` lists them while it is true.
    Only the owner sets it, with ``PATCH`` (a team report's server, for a
    team report), and every association starts false, a copy too. It has no
    effect on an association that no such row can name: a household
    report's, a team report's, or one naming only an API v1 report. The
    published page of a report doesn't depend on it.

    ``provisions`` holds the growth settings of each indexed change in the
    report's reform: the parameter's ``path`` and its ``growth`` keys, without
    values. A policy keeps only the yearly values that growth gives, so app v3
    reads the settings to reopen an indexed change as indexed. Rows saved
    before D1 · 5 hold full copies of the reform's changes, which reads return
    as those settings. The column is a temporary home: project 17 moves the
    settings into policies, and a later revision drops it.

    ``archived`` says whether the owner took the report out of their lists in
    app v3; the row, its ID and its links to other rows stay, its shareable
    link still reads it, and its shared and published reads say it is
    archived. Only its owner sets it, with ``PATCH``, and every association
    starts false; a team report has no owner, so it is never archived.
    """

    __tablename__ = "user_report_associations"
    __table_args__ = (
        sa.UniqueConstraint(
            "id",
            "country_id",
            name="uq_user_report_associations_id_country",
        ),
        # A published report's key names the saved report with its report,
        # so repointing a published saved report is refused.
        sa.UniqueConstraint("id", "report_id"),
        sa.CheckConstraint(
            "report_id IS NOT NULL OR legacy_report_id IS NOT NULL",
            name="ck_user_report_associations_report_ref",
        ),
        sa.CheckConstraint(
            "budget_window_years IS NULL OR budget_window_years BETWEEN 2 AND "
            f"{BUDGET_WINDOW_MAX_YEARS}",
            name="ck_user_report_associations_budget_window_years",
        ),
        # The current run is one of the saved report's own report's runs. Named
        # here: the naming convention's names are longer than PostgreSQL's
        # 63-character limit.
        sa.ForeignKeyConstraint(
            ["current_report_run_id", "report_id"],
            ["report_runs.id", "report_runs.report_id"],
            name="fk_user_report_associations_current_report_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["current_budget_window_run_id", "report_id"],
            ["budget_window_runs.id", "budget_window_runs.report_id"],
            name="fk_user_report_associations_current_budget_window_run",
            ondelete="RESTRICT",
        ),
        # The association a copy was made from; see the class docstring.
        sa.ForeignKeyConstraint(
            ["copied_from_user_report_id"],
            ["user_report_associations.id"],
            name="fk_user_report_associations_copied_from",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "current_report_run_id IS NULL OR current_budget_window_run_id IS NULL",
            name="ck_user_report_associations_one_current_run",
        ),
        # A key with a null column isn't checked, so a run needs the report.
        sa.CheckConstraint(
            "(current_report_run_id IS NULL AND current_budget_window_run_id IS NULL)"
            " OR report_id IS NOT NULL",
            name="ck_user_report_associations_current_run_report",
        ),
        sa.UniqueConstraint(
            "id",
            "user_id",
            "country_id",
            name="uq_user_report_associations_id_user_country",
        ),
        # A user's association, or a team report its creating server holds.
        sa.CheckConstraint(
            "(user_id IS NULL) <> (created_by_client_id IS NULL)",
            name="ck_user_report_associations_user_or_client",
        ),
        sa.Index(
            "ix_user_reports_country_user_created_id",
            "country_id",
            "user_id",
            "created_at",
            "id",
        ),
        sa.Index(
            "ix_user_reports_country_legacy_report",
            "country_id",
            "legacy_report_id",
        ),
    )

    # Null for a team report, which belongs to no user (see above).
    user_id: UUID | None = Field(
        foreign_key="users.id",
        ondelete="CASCADE",
        index=True,
    )
    # The Auth0 client ID of the server that created a team report; null for
    # a user's association.
    created_by_client_id: str | None = Field(default=None, sa_type=sa.Text)
    report_id: UUID | None = Field(
        default=None,
        foreign_key="reports.id",
        ondelete="RESTRICT",
        index=True,
    )
    legacy_report_id: int | None = Field(default=None, sa_type=sa.BigInteger)
    country_id: str = Field(
        max_length=2,
        foreign_key="countries.id",
        ondelete="RESTRICT",
    )
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, sa_type=sa.Text)
    user_policy_id: UUID | None = Field(
        default=None,
        foreign_key="user_policies.id",
        ondelete="SET NULL",
        index=True,
    )
    # The same owner's saved reform the report was compared with, when the
    # comparison was not current law; its name is the baseline's label.
    baseline_user_policy_id: UUID | None = Field(
        default=None,
        foreign_key="user_policies.id",
        ondelete="SET NULL",
        index=True,
    )
    source_note: str | None = Field(default=None, sa_type=sa.Text)
    # The growth settings of the reform's indexed changes (see above).
    provisions: list[Any] | None = Field(default=None, sa_type=_jsonb_type())
    validation: dict[str, Any] | None = Field(default=None, sa_type=_jsonb_type())
    # Years in the budget window run with the report, from the report's year.
    budget_window_years: int | None = Field(default=None, sa_type=sa.SmallInteger)
    last_run_at: datetime | None = Field(
        default=None,
        sa_type=sa.DateTime(timezone=True),
    )
    # The run the saved report's page shows; see the class docstring.
    current_report_run_id: UUID | None = Field(default=None, index=True)
    current_budget_window_run_id: UUID | None = Field(default=None, index=True)
    # Whether only the owner changes the runs, and a copy's source; see the
    # class docstring.
    owner_chooses_run: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )
    copied_from_user_report_id: UUID | None = Field(default=None, index=True)
    # Whether the owner archived it; see the class docstring.
    archived: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )
    # Whether its link lists its households; see the class docstring.
    show_households: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )
    # Retired; see the module docstring.
    country: str | None = Field(default=None, max_length=16)
    label: str | None = Field(default=None, max_length=255)

    user: User | None = Relationship(back_populates="report_associations")


# A user-report association, by its ID, owner and country.
_USER_REPORT_KEY_COLUMNS = (
    "user_report_associations.id",
    "user_report_associations.user_id",
    "user_report_associations.country_id",
)
# A user-household association, by its ID, owner and country.
_USER_HOUSEHOLD_KEY_COLUMNS = (
    "user_household_associations.id",
    "user_household_associations.user_id",
    "user_household_associations.country_id",
)


class UserReportUserHousehold(TimestampedModel, table=True):
    """A user-household association linked to a society-wide user-report association.

    One row links one user-household association (``user_household_id``) to
    one user-report association of an economy report or a budget window
    (``user_report_id``) for one ``year``, at most once, and names the
    household report calculated for it (``report_id``) and the run of that
    report the user-report association's Household tab shows
    (``current_report_run_id``). Report types live on ``reports``, so the
    database can't check them: API v1 checks that the user-report association
    names an economy report or a budget window and that ``report_id`` is a
    household report.

    Each association is a foreign key together with the row's ``user_id`` and
    ``country_id``, so both have that owner and country, and no row names a
    team report, which has no user. Both keys cascade
    deletes and updates: deleting either association, or the owner, deletes
    the row. Both are deferred, so PostgreSQL checks them when the
    transaction commits. Signing in to an account that already has a user
    moves the browser's associations to that user with one UPDATE per table,
    user-household associations before user-report associations
    (``reassign_user_associations``): the first update's cascade gives the
    row the new owner, which its user-report association has only after the
    second.

    The run is a foreign key together with ``report_id``, so it is one of
    that report's runs. Neither the report nor the run can be deleted while a
    row names it (``RESTRICT``).
    """

    __tablename__ = "user_report_user_households"
    __table_args__ = (
        # Named here: the naming convention's names are longer than
        # PostgreSQL's 63-character limit.
        sa.ForeignKeyConstraint(
            ["user_report_id", "user_id", "country_id"],
            list(_USER_REPORT_KEY_COLUMNS),
            name="fk_user_report_user_households_user_report",
            ondelete="CASCADE",
            onupdate="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["user_household_id", "user_id", "country_id"],
            list(_USER_HOUSEHOLD_KEY_COLUMNS),
            name="fk_user_report_user_households_user_household",
            ondelete="CASCADE",
            onupdate="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["current_report_run_id", "report_id"],
            ["report_runs.id", "report_runs.report_id"],
            name="fk_user_report_user_households_current_report_run",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "user_report_id",
            "user_household_id",
            "year",
            name="uq_user_report_user_households_link",
        ),
        sa.CheckConstraint(
            "year BETWEEN 1900 AND 2200",
            name="ck_user_report_user_households_year",
        ),
    )

    user_report_id: UUID
    # Indexed for deleting a user-household association, which deletes its
    # rows, and for finding the rows to move when it names another household.
    user_household_id: UUID = Field(index=True)
    user_id: UUID
    country_id: str = Field(max_length=2)
    # The year the household report calculates.
    year: int
    report_id: UUID = Field(
        foreign_key="reports.id",
        ondelete="RESTRICT",
        index=True,
    )
    current_report_run_id: UUID = Field(index=True)


# A user asks for a report run by creating the report or by running it again;
# a system re-run is nobody's request.
_USER_REQUEST_TRIGGERS_SQL = ", ".join(
    f"'{trigger.value}'"
    for trigger in (ReportRunTrigger.INITIAL, ReportRunTrigger.MANUAL)
)


class UserReportRunAssociation(IdentifiedModel, table=True):
    """A user's request for a report run: the run they asked for, and when.

    The Public API records one each time a user creates a report (``trigger``
    ``initial``) or runs it again (``manual``), naming the run the simulation
    service created or joined, so users who ask for the same report share its
    run and each have a record of it, once per run. ``requested_at`` is when
    the user asked, the time the user sees. Deleted with the user;
    ``report_run_id`` is a foreign key to ``report_runs`` with ``RESTRICT``,
    so a run a user asked for can't be deleted.
    """

    __tablename__ = "user_report_run_associations"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "report_run_id"),
        sa.CheckConstraint(
            f"trigger IN ({_USER_REQUEST_TRIGGERS_SQL})",
            name="ck_user_report_run_associations_trigger",
        ),
    )

    user_id: UUID = Field(foreign_key="users.id", ondelete="CASCADE")
    report_run_id: UUID = Field(
        foreign_key="report_runs.id",
        ondelete="RESTRICT",
        index=True,
    )
    requested_at: datetime = Field(sa_type=sa.DateTime(timezone=True))
    trigger: ReportRunTrigger = Field(
        sa_type=enum_type(ReportRunTrigger, "v2_report_run_trigger"),
    )

    user: User = Relationship(back_populates="report_run_associations")
