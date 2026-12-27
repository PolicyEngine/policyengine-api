"""Answers to the failures of a PATCH that moves household links.

``PATCH /v2/user-reports/{association_id}`` naming another report, and
``PATCH /v2/user-households/{association_id}`` naming another household,
move the association's household links: each link that stays gets a household
report created through the simulation service, as ``POST
/v2/user-reports/{user_report_id}/households`` creates one, sometimes of a
household's copy into the link's year. The first can also delete a link, when
another of the same user-household association takes the year it would move
to. ``answer_link_moves`` answers the failures of creating those copies and
reports as that POST does, and raises every other failure for the user
routes' answers (``user_resource_operation``), so a PATCH that moves no link
answers as it always has.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn, TypeVar

from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.v2.errors_support import V2ErrorMapping
from policyengine_api.fastapi_routes.v2.report_creation_support import (
    REPORT_ERROR_MAPPINGS,
    REPORT_REFUSALS,
    answer_report_creation,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    simulation_resource_operation,
)
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationVariablesUnknownError,
)
from policyengine_api.services.v2.policies.validators import (
    PolicyParametersMissingError,
)
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdCopyRefusedError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.responses import JSONResponse

# Refusals a caller can act on carry their own message and are not logged.
LINK_MOVE_REFUSALS: tuple[type[Exception], ...] = (
    HouseholdCopyRefusedError,
    *REPORT_REFUSALS,
)
LINK_MOVE_ERROR_MAPPINGS = (
    V2ErrorMapping((HouseholdCopyRefusedError,), 422),
    *REPORT_ERROR_MAPPINGS,
)
# The failures answered here: those the mappings name, and the calculation
# refusals simulation_resource_operation answers with their codes. A missing
# v2 database configuration is left to the user routes, which answer it as
# they always have.
_LINK_MOVE_FAILURES: tuple[type[Exception], ...] = (
    PolicyParametersMissingError,
    HouseholdCalculationVariablesUnknownError,
    *(
        error_type
        for mapping in LINK_MOVE_ERROR_MAPPINGS
        for error_type in mapping.error_types
        if error_type is not V2ConfigurationError
    ),
)

OperationT = TypeVar("OperationT")


def _link_move_failure_answer(error: Exception) -> JSONResponse:
    """Answer a failure of creating a moved link's copy or household report.

    ``simulation_resource_operation`` answers it, and logs it unless the
    caller can act on it, as the link POST's failures are answered.
    """

    def failed() -> NoReturn:
        raise error

    return simulation_resource_operation(
        failed,
        LINK_MOVE_ERROR_MAPPINGS,
        refusals=LINK_MOVE_REFUSALS,
        event="v2_household_link_move_failed",
        fallback_message="V2 user operation failed",
    )


def answer_link_moves(
    operation: Callable[[], OperationT],
) -> OperationT | JSONResponse:
    """Run a PATCH that may move household links, answering what moving them failed.

    A household report the simulation service created is named in the
    answer, as ``answer_report_creation`` names it; a copy that can't be
    made answers 422; and the simulation service's and the report
    service's other failures are answered as the link POST answers them.
    Every other failure is raised, for the user routes' answers.
    """
    try:
        return answer_report_creation(operation)
    except _LINK_MOVE_FAILURES as error:
        return _link_move_failure_answer(error)
