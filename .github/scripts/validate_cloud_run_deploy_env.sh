#!/usr/bin/env bash

set -euo pipefail

source .github/scripts/cloud_run_env.sh
source .github/scripts/simulation_entrypoint_env.sh
cloud_run_set_defaults

bash .github/scripts/validate_database_environment.sh runtime

# Cloud Run rejects deploys where the traffic tag and service name together
# exceed 46 characters (they form the tag URL's DNS label). Fail fast here
# with a clear message instead of at gcloud.
combined_length=$(( ${#CLOUD_RUN_TAG} + ${#CLOUD_RUN_SERVICE} ))
if (( combined_length > 46 )); then
  echo "Cloud Run tag '${CLOUD_RUN_TAG}' (${#CLOUD_RUN_TAG}) + service '${CLOUD_RUN_SERVICE}' (${#CLOUD_RUN_SERVICE}) = ${combined_length} characters exceeds Cloud Run's 46-character combined limit." >&2
  exit 1
fi

cloud_run_require_env \
  CLOUD_RUN_PROJECT \
  CLOUD_RUN_REGION \
  CLOUD_RUN_SERVICE \
  CLOUD_RUN_ARTIFACT_REPOSITORY \
  CLOUD_RUN_IMAGE_URI \
  CLOUD_RUN_TAG \
  CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT \
  POLICYENGINE_DB_INSTANCE_CONNECTION_NAME \
  CLOUD_RUN_POLICYENGINE_DB_PASSWORD_SECRET \
  CLOUD_RUN_OPENAI_API_KEY_SECRET \
  CLOUD_RUN_PE_UK_PRIVATE_HF_READ_TOKEN_SECRET \
  CLOUD_RUN_RUNTIME_CACHE_URL_SECRET \
  CLOUD_RUN_RUNTIME_CACHE_CA_CERT_SECRET \
  CLOUD_RUN_RUNTIME_CACHE_ENVIRONMENT \
  CLOUD_RUN_VPC_NETWORK \
  CLOUD_RUN_VPC_SUBNET \
  CLOUD_RUN_VPC_EGRESS \
  OBSERVABILITY_SERVICE_NAMESPACE \
  OBSERVABILITY_TRACE_PROJECT_ID \
  OTEL_EXPORTER_OTLP_ENDPOINT \
  POLICYENGINE_OTEL_GOOGLE_AUDIENCE \
  V2_SUPABASE_PROJECT_REF \
  V2_SUPABASE_ENVIRONMENT \
  V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE \
  SIM_ENTRYPOINT \
  ROUTE_IMPL_HEALTH \
  ROUTE_IMPL_SPECIFICATION \
  ROUTE_IMPL_METADATA \
  ROUTE_IMPL_POLICY \
  ROUTE_IMPL_HOUSEHOLD \
  DB_READ_POLICY \
  DB_WRITE_POLICY \
  DB_READ_HOUSEHOLD \
  DB_WRITE_HOUSEHOLD \
  GATEWAY_AUTH_ISSUER \
  GATEWAY_AUTH_AUDIENCE \
  GATEWAY_AUTH_CLIENT_ID \
  GATEWAY_AUTH_CLIENT_SECRET_RESOURCE \
  PUBLIC_API_AUTH_REQUIRED

for selector in \
  ROUTE_IMPL_HEALTH \
  ROUTE_IMPL_SPECIFICATION \
  ROUTE_IMPL_METADATA \
  ROUTE_IMPL_POLICY; do
  value="${!selector}"
  case "${value}" in
    flask_fallback|fastapi_native) ;;
    *)
      printf '%s=%s is invalid; expected flask_fallback or fastapi_native\n' \
        "${selector}" "${value}" >&2
      exit 1
      ;;
  esac
done

if [[ "${ROUTE_IMPL_HOUSEHOLD}" != "flask_fallback" ]]; then
  printf '%s=%s is invalid; expected flask_fallback during Stage 11\n' \
    "ROUTE_IMPL_HOUSEHOLD" "${ROUTE_IMPL_HOUSEHOLD}" >&2
  exit 1
fi

if [[ "${DB_READ_POLICY}" != "cloud_sql" ]]; then
  printf '%s=%s is invalid; expected cloud_sql\n' \
    "DB_READ_POLICY" "${DB_READ_POLICY}" >&2
  exit 1
fi

case "${DB_WRITE_POLICY}" in
  cloud_sql|dual_write) ;;
  *)
    printf '%s=%s is invalid; expected cloud_sql or dual_write\n' \
      "DB_WRITE_POLICY" "${DB_WRITE_POLICY}" >&2
    exit 1
    ;;
esac

if [[ "${DB_READ_HOUSEHOLD}" != "cloud_sql" ]]; then
  printf '%s=%s is invalid; expected cloud_sql\n' \
    "DB_READ_HOUSEHOLD" "${DB_READ_HOUSEHOLD}" >&2
  exit 1
fi

case "${DB_WRITE_HOUSEHOLD}" in
  cloud_sql|dual_write) ;;
  *)
    printf '%s=%s is invalid; expected cloud_sql or dual_write\n' \
      "DB_WRITE_HOUSEHOLD" "${DB_WRITE_HOUSEHOLD}" >&2
    exit 1
    ;;
esac

# Signed-in user routes fail closed without Auth0 settings. When required,
# the issuer and audience must be present; otherwise they are set together
# or not at all.
case "${PUBLIC_API_AUTH_REQUIRED}" in
  0|1) ;;
  *)
    printf '%s=%s is invalid; expected 0 or 1\n' \
      "PUBLIC_API_AUTH_REQUIRED" "${PUBLIC_API_AUTH_REQUIRED}" >&2
    exit 1
    ;;
esac
if [[ "${PUBLIC_API_AUTH_REQUIRED}" == "1" ]]; then
  cloud_run_require_env PUBLIC_API_AUTH_ISSUER PUBLIC_API_AUTH_AUDIENCE
fi
if [[ -n "${PUBLIC_API_AUTH_ISSUER:-}" && -z "${PUBLIC_API_AUTH_AUDIENCE:-}" ]] \
  || [[ -z "${PUBLIC_API_AUTH_ISSUER:-}" && -n "${PUBLIC_API_AUTH_AUDIENCE:-}" ]]; then
  echo "Set both PUBLIC_API_AUTH_ISSUER and PUBLIC_API_AUTH_AUDIENCE, or neither" >&2
  exit 1
fi
if [[ -n "${PUBLIC_API_AUTH_ISSUER:-}" && "${PUBLIC_API_AUTH_ISSUER}" != https://* ]]; then
  echo "PUBLIC_API_AUTH_ISSUER must be an absolute HTTPS URL" >&2
  exit 1
fi

# API v2's MCP server at /v2/mcp (policyengine_api.fastapi_routes.v2.mcp).
# Its address is also the audience of the tokens the MCP tenant issues for
# it, so it must differ from API v1's own audience: each refuses the other's
# tokens. Every deployment that signs users in serves it; one without users'
# sign-in can't, so it must leave the address unset.
mcp_url="${PUBLIC_API_MCP_RESOURCE_URL:-}"
if [[ -n "${PUBLIC_API_AUTH_ISSUER:-}" ]]; then
  cloud_run_require_env PUBLIC_API_MCP_RESOURCE_URL
elif [[ -n "${mcp_url}" ]]; then
  echo "PUBLIC_API_MCP_RESOURCE_URL requires PUBLIC_API_AUTH_ISSUER" >&2
  exit 1
fi
mcp_url_pattern='^https://[^/?#@[:space:]]+/v2/mcp$'
if [[ -n "${mcp_url}" && ! "${mcp_url}" =~ ${mcp_url_pattern} ]]; then
  echo "PUBLIC_API_MCP_RESOURCE_URL must be an https address whose path is /v2/mcp, with no query or fragment" >&2
  exit 1
fi
if [[ -n "${mcp_url}" && "${mcp_url%/}" == "${PUBLIC_API_AUTH_AUDIENCE%/}" ]]; then
  echo "PUBLIC_API_MCP_RESOURCE_URL must differ from PUBLIC_API_AUTH_AUDIENCE" >&2
  exit 1
fi
# The MCP tenant, the Auth0 tenant that issues the MCP server's tokens and
# signs people in through the users' tenant. It is its own tenant, so it
# differs from the users' tenant and from the server tenant.
# An issuer as the app compares it: without surrounding spaces or any
# trailing slash.
comparable_issuer() {
  local issuer="$1"
  issuer="${issuer#"${issuer%%[![:space:]]*}"}"
  issuer="${issuer%"${issuer##*[![:space:]]}"}"
  while [[ "${issuer}" == */ ]]; do
    issuer="${issuer%/}"
  done
  printf '%s' "${issuer}"
}
mcp_issuer="${PUBLIC_API_MCP_AUTH_ISSUER:-}"
if [[ -n "${mcp_url}" ]]; then
  cloud_run_require_env PUBLIC_API_MCP_AUTH_ISSUER
elif [[ -n "${mcp_issuer}" ]]; then
  echo "PUBLIC_API_MCP_AUTH_ISSUER requires PUBLIC_API_MCP_RESOURCE_URL" >&2
  exit 1
fi
# One slash at its end: the app removes every trailing slash before it
# compares issuers, and the comparisons below remove one.
mcp_issuer_pattern='^https://[^/?#@[:space:]]+(/[^?#@[:space:]]*[^/?#@[:space:]])?/$'
if [[ -n "${mcp_issuer}" && ! "${mcp_issuer}" =~ ${mcp_issuer_pattern} ]]; then
  echo "PUBLIC_API_MCP_AUTH_ISSUER must be an https address ending in /, with one slash at its end and no query or fragment" >&2
  exit 1
fi
if [[ -n "${mcp_issuer}" ]]; then
  for other_issuer_setting in PUBLIC_API_AUTH_ISSUER PUBLIC_API_SERVER_AUTH_ISSUER; do
    other_issuer="$(comparable_issuer "${!other_issuer_setting:-}")"
    if [[ -n "${other_issuer}" \
      && "$(comparable_issuer "${mcp_issuer}")" == "${other_issuer}" ]]; then
      echo "PUBLIC_API_MCP_AUTH_ISSUER must differ from ${other_issuer_setting}" >&2
      exit 1
    fi
  done
fi
# Optional: the domain check file Google's Connected Apps platform reads. It
# must be one JSON object, and the deploy joins its settings with "|".
google_file="${PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE:-}"
if [[ -n "${google_file}" ]]; then
  if [[ "${google_file}" == *"|"* ]] || ! python3 -I -c '
import json
import sys

sys.exit(0 if isinstance(json.loads(sys.argv[1]), dict) else 1)
' "${google_file}" 2>/dev/null; then
    echo "PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE must be a JSON object without |" >&2
    exit 1
  fi
fi

# Optional: the issuer of server tokens, API v1's own Auth0 tenant (decision
# 1.1 · 5). Server tokens carry the same audience as users' tokens, and the
# two issuers must differ, because the server issuer's tokens are accepted only
# from clients. A client's token is a server credential when its permissions
# hold internal_api:access, which Auth0 gives it from the client's grant, so
# no setting names the servers. Unset accepts no server token.
server_issuer="${PUBLIC_API_SERVER_AUTH_ISSUER:-}"
if [[ -n "${server_issuer}" ]]; then
  if [[ "${server_issuer}" != https://* ]]; then
    echo "PUBLIC_API_SERVER_AUTH_ISSUER must be an absolute HTTPS URL" >&2
    exit 1
  fi
  if [[ -z "${PUBLIC_API_AUTH_AUDIENCE:-}" ]]; then
    echo "PUBLIC_API_SERVER_AUTH_ISSUER requires PUBLIC_API_AUTH_AUDIENCE" >&2
    exit 1
  fi
  users_issuer="${PUBLIC_API_AUTH_ISSUER:-}"
  if [[ -n "${users_issuer}" && "${server_issuer%/}" == "${users_issuer%/}" ]]; then
    echo "PUBLIC_API_SERVER_AUTH_ISSUER must differ from PUBLIC_API_AUTH_ISSUER" >&2
    exit 1
  fi
fi

# Optional: 1 refuses every request without a server credential outside the
# public routes. Unset, empty or 0 keeps enforcement off; the deploy writes 0.
# Switching it on without the server issuer would refuse every request.
server_credential_required="${PUBLIC_API_SERVER_CREDENTIAL_REQUIRED:-}"
case "${server_credential_required}" in
  ""|0|1) ;;
  *)
    printf '%s=%s is invalid; expected 0 or 1\n' \
      "PUBLIC_API_SERVER_CREDENTIAL_REQUIRED" "${server_credential_required}" >&2
    exit 1
    ;;
esac
if [[ "${server_credential_required}" == "1" && -z "${server_issuer}" ]]; then
  echo "PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=1 requires PUBLIC_API_SERVER_AUTH_ISSUER" >&2
  exit 1
fi

auth0_management_count=0
for name in \
  AUTH0_MANAGEMENT_DOMAIN \
  AUTH0_MANAGEMENT_CLIENT_ID \
  AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE; do
  if [[ -n "${!name:-}" ]]; then
    auth0_management_count=$((auth0_management_count + 1))
  fi
done
if (( auth0_management_count != 0 && auth0_management_count != 3 )); then
  echo "Set AUTH0_MANAGEMENT_DOMAIN, AUTH0_MANAGEMENT_CLIENT_ID, and AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE together, or none" >&2
  exit 1
fi
# The staging live test deletes its own account through DELETE /v2/me. With
# Management API deletion configured, that would delete the CI user from
# Auth0, so only production may configure it.
if (( auth0_management_count != 0 )) && [[ "${DEPLOYMENT_ENVIRONMENT}" != "production" ]]; then
  echo "AUTH0_MANAGEMENT_* settings are production-only; unset them for ${DEPLOYMENT_ENVIRONMENT}" >&2
  exit 1
fi

# Optional: the admin user routes read users' emails and names from Auth0
# through a read-only (read:users) client. It can't delete users, so staging
# and production may both configure it.
auth0_user_profiles_count=0
for name in \
  AUTH0_USER_PROFILES_DOMAIN \
  AUTH0_USER_PROFILES_CLIENT_ID \
  AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE; do
  if [[ -n "${!name:-}" ]]; then
    auth0_user_profiles_count=$((auth0_user_profiles_count + 1))
  fi
done
if (( auth0_user_profiles_count != 0 && auth0_user_profiles_count != 3 )); then
  echo "Set AUTH0_USER_PROFILES_DOMAIN, AUTH0_USER_PROFILES_CLIENT_ID, and AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE together, or none" >&2
  exit 1
fi
# Only identities from the users' issuer are looked up, so without it the
# profiles would be read for nobody.
if (( auth0_user_profiles_count != 0 )) && [[ -z "${PUBLIC_API_AUTH_ISSUER:-}" ]]; then
  echo "AUTH0_USER_PROFILES_* settings need PUBLIC_API_AUTH_ISSUER" >&2
  exit 1
fi

# The app's address, which emails and the MCP server's links point into.
# The links open the app, so its address is HTTPS, and has no query or
# fragment for the links' paths to follow.
cloud_run_require_env POLICYENGINE_APP_URL
app_url_pattern='^https://[^/?#[:space:]]+(/[^?#[:space:]]*)?$'
if [[ ! "${POLICYENGINE_APP_URL}" =~ ${app_url_pattern} ]]; then
  echo "POLICYENGINE_APP_URL must be an https address with no query or fragment" >&2
  exit 1
fi

# Optional: invitation and type-change emails go through Postmark only when
# its server token's Secret Manager version and the sender address are both
# set. Staging and production may both configure it, each with its own
# Postmark server.
postmark_count=0
for name in \
  POSTMARK_SERVER_TOKEN_SECRET_RESOURCE \
  POSTMARK_SENDER_ADDRESS; do
  if [[ -n "${!name:-}" ]]; then
    postmark_count=$((postmark_count + 1))
  fi
done
if (( postmark_count != 0 && postmark_count != 2 )); then
  echo "Set POSTMARK_SERVER_TOKEN_SECRET_RESOURCE and POSTMARK_SENDER_ADDRESS together, or neither" >&2
  exit 1
fi

selected_url_env="$(
  simulation_entrypoint_url_env_name "${SIM_ENTRYPOINT}"
)"
cloud_run_require_env "${selected_url_env}"
