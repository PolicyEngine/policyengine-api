"""Flask routes for creating, reading and updating v1 report outputs."""

import json
import logging
from contextlib import suppress

import jsonschema
import pydantic
from flask import Blueprint, Response, current_app, request
from werkzeug.exceptions import BadRequest, Conflict, HTTPException, NotFound

from policyengine_api.constants import CURRENT_YEAR
from policyengine_api.data.v1_models import ReportOutput
from policyengine_api.services.report_output_service import (
    ReportOutputAlreadyCompleteError,
    ReportOutputService,
    ReportOutputView,
)
from policyengine_api.utils.payload_validators import validate_country

logger = logging.getLogger(__name__)

report_output_bp = Blueprint("report_output", __name__)
report_output_service = ReportOutputService()


def _serialize_v1_report_output(view: ReportOutputView) -> dict:
    """Project mapped report state onto the historical v1 response shape."""
    report_output = view.report_output
    result = {
        attribute.key: getattr(report_output, attribute.key)
        for attribute in ReportOutput.__mapper__.column_attrs
        if attribute.key not in {"output_verification", "creation_key"}
    }
    if view.response_id is not None:
        result["id"] = view.response_id
    if result.get("output") is not None and not isinstance(result["output"], str):
        result["output"] = json.dumps(result["output"])
    if view.display_run is not None:
        for field in ("requested_at", "started_at", "finished_at"):
            result[field] = report_output_service.format_run_timestamp(
                getattr(view.display_run, field)
            )
    return result


def _require_updated_report_output(
    view: ReportOutputView | None,
) -> ReportOutputView:
    """Return the updated report output, or raise BadRequest if nothing changed."""
    if view is None:
        msg = "No fields to update"
        raise BadRequest(msg)
    return view


@report_output_bp.route("/<country_id>/report", methods=["POST"])
@validate_country
def create_report_output(country_id: str) -> Response:
    """Create a new report output record with pending status.

    Args:
        country_id (str): The country ID.

    Request body should contain:
        - simulation_1_id (int): The first simulation ID (required)
        - simulation_2_id (int | None): The second simulation ID (optional, for
          comparisons)
        - year (str | None): The year for the report (optional)

    """
    payload = request.json
    if payload is None:
        msg = "Payload missing from request"
        raise BadRequest(msg)

    # Extract required fields
    simulation_1_id = payload.get("simulation_1_id")
    simulation_2_id = payload.get("simulation_2_id")  # Optional
    year = payload.get("year", CURRENT_YEAR)  # Default to current year as string

    # Validate required fields
    if simulation_1_id is None:
        msg = "simulation_1_id is required"
        raise BadRequest(msg)
    if not isinstance(simulation_1_id, int):
        msg = "simulation_1_id must be an integer"
        raise BadRequest(msg)
    if simulation_2_id is not None and not isinstance(simulation_2_id, int):
        msg = "simulation_2_id must be an integer or null"
        raise BadRequest(msg)
    if not isinstance(year, str):
        msg = "year must be a string"
        raise BadRequest(msg)

    try:
        creation = report_output_service.create_or_reuse_report_output(
            country_id=country_id,
            simulation_1_id=simulation_1_id,
            simulation_2_id=simulation_2_id,
            year=year,
        )
        result = _serialize_v1_report_output(creation.view)
        message = (
            "Report output created successfully"
            if creation.created
            else "Report output already exists"
        )
        status_code = 201 if creation.created else 200

        response_body = {
            "status": "ok",
            "message": message,
            "result": result,
        }

        return Response(
            json.dumps(response_body),
            status=status_code,
            mimetype="application/json",
        )

    except HTTPException:
        # Let explicit client-error responses (BadRequest/NotFound/etc.) pass
        # through without being logged as "Unexpected error".
        raise
    except (ValueError, pydantic.ValidationError, jsonschema.ValidationError) as e:
        current_app.logger.warning(
            "Bad request creating report output for country %s: %s", country_id, e
        )
        msg = f"Failed to create report output: {e}"
        raise BadRequest(msg) from e
    except Exception:
        current_app.logger.exception(
            "Unexpected error creating report output for country %s", country_id
        )
        raise


@report_output_bp.route("/<country_id>/report/<int:report_id>", methods=["GET"])
@validate_country
def get_report_output(country_id: str, report_id: int) -> Response:
    """Get a report output record by ID.

    An ID stored under an outdated cache version serves the current report for
    the same simulations and year, under the requested ID.

    The response result may include requested_at, started_at, and finished_at
    values projected from the selected report_output_runs row. Those fields are
    base report execution metadata, not user-specific user-report association
    last-run metadata.

    Args:
        country_id (str): The country ID.
        report_id (int): The report output ID.

    """
    view = report_output_service.resolve_report_output(country_id, report_id)
    if view is None:
        msg = f"Report #{report_id} not found."
        raise NotFound(msg)
    result = _serialize_v1_report_output(view)

    response_body = {
        "status": "ok",
        "message": None,
        "result": result,
    }

    return Response(
        json.dumps(response_body),
        status=200,
        mimetype="application/json",
    )


def _normalize_report_update_id(report_id: object) -> int:
    """Read an integer ID or its legacy decimal string spelling."""
    if isinstance(report_id, str) and report_id.isascii() and report_id.isdecimal():
        with suppress(ValueError):
            report_id = int(report_id)
    if isinstance(report_id, bool) or not isinstance(report_id, int):
        msg = "id must be an integer or a decimal string"
        raise BadRequest(msg)
    return report_id


def _require_report_update(status: object, output: object) -> None:
    """Raise BadRequest when the update's status and output do not agree."""
    if status is not None and status not in [
        "pending",
        "running",
        "complete",
        "error",
    ]:
        msg = "status must be 'pending', 'running', 'complete', or 'error'"
        raise BadRequest(msg)

    if status == "complete" and output is None:
        msg = "output is required when status is 'complete'"
        raise BadRequest(msg)


@report_output_bp.route("/<country_id>/report", methods=["PATCH"])
@validate_country
def update_report_output(country_id: str) -> Response:
    """Update a report output record with results or error.

    An ID stored under an outdated cache version updates the current report that
    GET serves for that ID, and the response keeps the requested ID.
    A complete household result verified for the report's cache version is final
    unless a server-started rerun is active.

    Args:
        country_id (str): The country ID.

    Request body can contain:
        - id (int or decimal string): The report output ID.
        - status (str): The new status ('pending', 'running', 'complete', or 'error')
        - output (dict): The result output (for complete status)
        - api_version (str): The API version of the report
        - error_message (str): The error message (for error status)

    """
    payload = request.json
    if payload is None:
        msg = "Payload missing from request"
        raise BadRequest(msg)
    if not isinstance(payload, dict):
        msg = "Update payload must be a JSON object"
        raise BadRequest(msg)

    # Extract optional fields
    status = payload.get("status")
    report_id = _normalize_report_update_id(payload.get("id"))
    output = payload.get("output")
    error_message = payload.get("error_message")
    logger.debug("Updating report #%s for country %s", report_id, country_id)

    _require_report_update(status, output)

    try:
        view = _require_updated_report_output(
            report_output_service.update_report_output(
                country_id=country_id,
                report_id=report_id,
                status=status,
                output=output,
                error_message=error_message,
            )
        )
        result = _serialize_v1_report_output(view)

        response_body = {
            "status": "ok",
            "message": "Report output updated successfully",
            "result": result,
        }

        return Response(
            json.dumps(response_body),
            status=200,
            mimetype="application/json",
        )

    except LookupError:
        msg = f"Report #{report_id} not found."
        raise NotFound(msg) from None
    except ReportOutputAlreadyCompleteError as error:
        raise Conflict(str(error)) from None
    except HTTPException:
        # Let explicit client-error responses (BadRequest/NotFound/etc.) pass
        # through without being logged as "Unexpected error".
        raise
    except (ValueError, pydantic.ValidationError, jsonschema.ValidationError) as e:
        current_app.logger.warning(
            "Bad request updating report #%s for country %s: %s",
            report_id,
            country_id,
            e,
        )
        msg = f"Failed to update report output: {e}"
        raise BadRequest(msg) from e
    except Exception:
        current_app.logger.exception(
            "Unexpected error updating report #%s for country %s",
            report_id,
            country_id,
        )
        raise
