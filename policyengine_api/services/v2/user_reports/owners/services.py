"""Whose user-report associations a request reads and writes.

A user's own associations, by the user's ID, or the team reports a server
created, by its ``TeamReportPrincipal``: user-report associations with no
user, which a server holding the team-report permission writes through the
same service functions. A team report names a detailed-save report or a v1
report output, as a user's association does, and links to no user-policy
association. No user requests its runs, so API v1 sets its ``last_run_at``,
and no user's lists show it, so it is never archived.

A new association's ``owner_chooses_run`` is true when its runs change only
when its owner chooses: a team report, an author's or admin's association,
or a copy of an association where it is true.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.data.v2.models import UserType
from policyengine_api.data.v2.models.base import utc_now
from policyengine_api.services.v2.identity.services import (
    resolve_principal_user_for_read_in_session,
    resolve_principal_user_in_session,
)
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.identity.validators import user_type_meets_minimum
from policyengine_api.services.v2.report_run_records.database_connectors import (
    reads as record_reads,
)
from policyengine_api.services.v2.user_reports.database_connectors.reads import (
    lock_copy_source_row,
    read_owned_user_policy_exists,
)
from policyengine_api.services.v2.user_reports.types import UserReportCreator
from policyengine_api.services.v2.user_reports.validators import (
    TEAM_REPORT_ARCHIVE_MESSAGE,
    TEAM_REPORT_POLICY_LINK_MESSAGE,
    TeamReportReferenceError,
    require_copy_names_source_report,
    require_copy_source,
    require_owned_user_policy,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserReportAssociation
    from policyengine_api.services.v2.identity.types import (
        UserReportOwner,
        UserReportPrincipal,
    )
    from policyengine_api.services.v2.user_reports.types import (
        UserReportCreateFields,
        UserReportUpdateInput,
    )


def resolve_writer_owner_in_session(
    session: Session, principal: UserReportPrincipal, *, country_id: str
) -> UserReportOwner:
    """Return whose associations a write reads and changes.

    A user's ID, provisioning the user on first use; a team-report principal
    is itself the owner, and the write reads and changes only the team
    reports that server created.
    """
    if isinstance(principal, TeamReportPrincipal):
        return principal
    return resolve_principal_user_in_session(
        session, principal, country_id=country_id
    ).user_id


def resolve_creator_in_session(
    session: Session, principal: UserReportPrincipal, *, country_id: str
) -> UserReportCreator:
    """Return who a new association belongs to, as ``resolve_writer_owner_in_session``.

    A team report's runs change only when its server chooses. A user's
    association's change only when the user chooses if the user is an author
    or admin now; a later change of the user's type leaves the association
    as it is.
    """
    if isinstance(principal, TeamReportPrincipal):
        return UserReportCreator(owner=principal, owner_chooses_run=True)
    user = resolve_principal_user_in_session(session, principal, country_id=country_id)
    return UserReportCreator(
        owner=user.user_id,
        owner_chooses_run=user_type_meets_minimum(user.user_type, UserType.AUTHOR),
    )


def copy_source_owner_chooses_run(
    session: Session, fields: UserReportCreateFields
) -> bool:
    """Return the ``owner_chooses_run`` of the association a copy is made from.

    False when the new association names no source. The source may belong to
    anyone, but must be in the same country, or CopySourceNotFoundError is
    raised, and name the copy's report, or CopySourceReportConflictError is
    raised. It is locked until the write's transaction ends.
    """
    source_id = fields.copied_from_user_report_id
    if source_id is None:
        return False
    source = require_copy_source(
        lock_copy_source_row(
            session, country_id=fields.country_id, association_id=source_id
        ),
        source_id=source_id,
        country_id=fields.country_id,
    )
    require_copy_names_source_report(
        source,
        report_id=fields.report_id,
        legacy_report_id=fields.legacy_report_id,
    )
    return source.owner_chooses_run


def resolve_reader_owner_in_session(
    session: Session, principal: UserReportPrincipal, *, country_id: str
) -> UserReportOwner | None:
    """Return whose associations a read may return, provisioning no one.

    A signed-out browser that has never saved anything owns nothing: None. A
    team-report principal reads only the team reports that server created.
    """
    if isinstance(principal, TeamReportPrincipal):
        return principal
    user = resolve_principal_user_for_read_in_session(
        session, principal, country_id=country_id
    )
    return None if user is None else user.user_id


def refuse_team_report_archive(
    *, principal: UserReportPrincipal, association_input: UserReportUpdateInput
) -> None:
    """Raise TeamReportReferenceError when an update of a team report sets ``archived``.

    A team report has no owner, so nobody's lists in app v3 show it, and its
    ``archived`` stays false; a user's update may set it either way. It reads
    nothing, so the update checks it before anything else.
    """
    if (
        isinstance(principal, TeamReportPrincipal)
        and "archived" in association_input.model_fields_set
    ):
        raise TeamReportReferenceError(TEAM_REPORT_ARCHIVE_MESSAGE)


def validate_linked_user_policy(
    session: Session,
    *,
    owner: UserReportOwner,
    country_id: str,
    user_policy_id: UUID | None,
) -> None:
    """Check that a saved-reform link names the owner's saved policy in this country.

    A None link passes; otherwise raise AssociationLinkNotFoundError. A
    team report has no user, so it links to no user-policy association:
    TeamReportReferenceError.
    """
    if user_policy_id is None:
        return
    if isinstance(owner, TeamReportPrincipal):
        raise TeamReportReferenceError(TEAM_REPORT_POLICY_LINK_MESSAGE)
    require_owned_user_policy(
        owned=read_owned_user_policy_exists(
            session,
            user_id=owner,
            country_id=country_id,
            user_policy_id=user_policy_id,
        ),
        user_policy_id=user_policy_id,
    )


def saved_last_run_at(
    session: Session,
    *,
    owner: UserReportOwner,
    report_id: UUID | None,
    sent: datetime | None,
) -> datetime | None:
    """Return the last_run_at an association takes when saved or repointed.

    A team report has no user to have requested a run, so it takes the time
    of the write, from API v1's clock, whether it names a detailed-save
    report (``report_id``) or only a v1 report output (None). A user's
    association naming a detailed-save report takes the user's newest
    request for one of that report's runs, or None; one naming only a v1
    report output keeps ``sent``, the time the caller sent.
    """
    if isinstance(owner, TeamReportPrincipal):
        return utc_now()
    if report_id is None:
        return sent
    return record_reads.read_newest_report_request(
        session, user_id=owner, report_id=report_id
    )


def team_report_update_values(
    association: UserReportAssociation, values: dict[str, Any]
) -> dict[str, Any]:
    """Return a team report's update values with the last_run_at it takes.

    The time of the update, from API v1's clock, when the update changes the
    report, detailed-save (``report_id``) or v1 (``legacy_report_id``), or its
    current run; otherwise the stored time stays. A ``last_run_at`` the
    server sends is ignored.
    """
    kept = {name: value for name, value in values.items() if name != "last_run_at"}
    repointed = any(
        kept.get(column, getattr(association, column)) != getattr(association, column)
        for column in (
            "report_id",
            "legacy_report_id",
            "current_report_run_id",
            "current_budget_window_run_id",
        )
    )
    return (kept | {"last_run_at": utc_now()}) if repointed else kept
