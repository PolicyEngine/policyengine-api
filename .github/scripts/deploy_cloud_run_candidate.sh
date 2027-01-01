#!/usr/bin/env bash

set -euo pipefail

source .github/scripts/cloud_run_env.sh
cloud_run_set_defaults

bash .github/scripts/validate_cloud_run_deploy_env.sh

# DEPLOYED_POLICYENGINE_VERSION and POLICYENGINE_VERSION_LIVE_SINCE, reported
# by GET /deployment.
live_since_vars="$(bash .github/scripts/resolve_policyengine_live_since.sh)"

env_vars=(
  "APP_ENVIRONMENT=${DEPLOYMENT_ENVIRONMENT}"
  "POLICYENGINE_DB_INSTANCE_CONNECTION_NAME=${POLICYENGINE_DB_INSTANCE_CONNECTION_NAME}"
  "POLICYENGINE_DB_USER=${POLICYENGINE_DB_USER:-policyengine}"
  "POLICYENGINE_DB_NAME=${POLICYENGINE_DB_NAME:-policyengine}"
  "GATEWAY_AUTH_REQUIRED=1"
  "GATEWAY_AUTH_ISSUER=${GATEWAY_AUTH_ISSUER}"
  "GATEWAY_AUTH_AUDIENCE=${GATEWAY_AUTH_AUDIENCE}"
  "GATEWAY_AUTH_CLIENT_ID=${GATEWAY_AUTH_CLIENT_ID}"
  "GATEWAY_AUTH_CLIENT_SECRET_RESOURCE=${GATEWAY_AUTH_CLIENT_SECRET_RESOURCE}"
  "SIM_ENTRYPOINT=${SIM_ENTRYPOINT}"
  "ROUTE_IMPL_HEALTH=${ROUTE_IMPL_HEALTH}"
  "ROUTE_IMPL_SPECIFICATION=${ROUTE_IMPL_SPECIFICATION}"
  "ROUTE_IMPL_METADATA=${ROUTE_IMPL_METADATA}"
  "ROUTE_IMPL_POLICY=${ROUTE_IMPL_POLICY}"
  "ROUTE_IMPL_HOUSEHOLD=${ROUTE_IMPL_HOUSEHOLD}"
  "DB_READ_POLICY=${DB_READ_POLICY}"
  "DB_WRITE_POLICY=${DB_WRITE_POLICY}"
  "DB_READ_HOUSEHOLD=${DB_READ_HOUSEHOLD}"
  "DB_WRITE_HOUSEHOLD=${DB_WRITE_HOUSEHOLD}"
  "SIM_COMPUTE_ECONOMY=old_gateway"
  "CLOUD_RUN_REVISION_TAG=${CLOUD_RUN_TAG}"
  "WEB_CONCURRENCY=${CLOUD_RUN_WEB_CONCURRENCY}"
  "RUNTIME_CACHE_MODE=deployed"
  "RUNTIME_CACHE_ENVIRONMENT=${CLOUD_RUN_RUNTIME_CACHE_ENVIRONMENT}"
  "RUNTIME_CACHE_SERVICE=api"
  "OBSERVABILITY_SERVICE_NAMESPACE=${OBSERVABILITY_SERVICE_NAMESPACE}"
  "OBSERVABILITY_TRACE_PROJECT_ID=${OBSERVABILITY_TRACE_PROJECT_ID}"
  "OTEL_EXPORTER_OTLP_ENDPOINT=${OTEL_EXPORTER_OTLP_ENDPOINT}"
  "OTEL_EXPORTER_OTLP_PROTOCOL=grpc"
  "OTEL_TRACES_EXPORTER=otlp"
  "OTEL_METRICS_EXPORTER=otlp"
  "OTEL_TRACES_SAMPLER_ARG=1.0"
  "POLICYENGINE_OTEL_GOOGLE_AUDIENCE=${POLICYENGINE_OTEL_GOOGLE_AUDIENCE}"
  "V2_SUPABASE_PROJECT_REF=${V2_SUPABASE_PROJECT_REF}"
  "V2_SUPABASE_ENVIRONMENT=${V2_SUPABASE_ENVIRONMENT}"
  "V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE=${V2_RUNTIME_DATABASE_URL_SECRET_RESOURCE}"
  "PUBLIC_API_AUTH_REQUIRED=${PUBLIC_API_AUTH_REQUIRED}"
  "PUBLIC_API_AUTH_ISSUER=${PUBLIC_API_AUTH_ISSUER:-}"
  "PUBLIC_API_AUTH_AUDIENCE=${PUBLIC_API_AUTH_AUDIENCE:-}"
  # Enforcement stays off unless the GitHub variable is 1.
  "PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=${PUBLIC_API_SERVER_CREDENTIAL_REQUIRED:-0}"
  # Empty accepts no server token (see validate_cloud_run_deploy_env.sh).
  "PUBLIC_API_SERVER_AUTH_ISSUER=${PUBLIC_API_SERVER_AUTH_ISSUER:-}"
  # API v2's MCP server at /v2/mcp: its address, which is also its tokens'
  # audience, and the MCP tenant that issues them. Empty serves no MCP
  # server, which validation allows only without users' sign-in.
  "PUBLIC_API_MCP_RESOURCE_URL=${PUBLIC_API_MCP_RESOURCE_URL:-}"
  "PUBLIC_API_MCP_AUTH_ISSUER=${PUBLIC_API_MCP_AUTH_ISSUER:-}"
  # The app's address, which emails and the MCP server's links point into.
  "POLICYENGINE_APP_URL=${POLICYENGINE_APP_URL}"
)
while IFS= read -r live_since_var; do
  env_vars+=("${live_since_var}")
done <<<"${live_since_vars}"

# Optional: account deletion removes the Auth0 user only when the Management
# API client is configured. Validation requires all three values or none.
if [[ -n "${AUTH0_MANAGEMENT_DOMAIN:-}" ]]; then
  env_vars+=(
    "AUTH0_MANAGEMENT_DOMAIN=${AUTH0_MANAGEMENT_DOMAIN}"
    "AUTH0_MANAGEMENT_CLIENT_ID=${AUTH0_MANAGEMENT_CLIENT_ID}"
    "AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE=${AUTH0_MANAGEMENT_CLIENT_SECRET_RESOURCE}"
  )
fi

# Optional: the admin user routes read users' emails and names from Auth0
# only when the read-only profile client is configured. Validation requires
# all three values or none.
if [[ -n "${AUTH0_USER_PROFILES_DOMAIN:-}" ]]; then
  env_vars+=(
    "AUTH0_USER_PROFILES_DOMAIN=${AUTH0_USER_PROFILES_DOMAIN}"
    "AUTH0_USER_PROFILES_CLIENT_ID=${AUTH0_USER_PROFILES_CLIENT_ID}"
    "AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE=${AUTH0_USER_PROFILES_CLIENT_SECRET_RESOURCE}"
  )
fi

# Optional: invitation and type-change emails go through Postmark only when
# its settings are set. Validation requires both values or neither.
if [[ -n "${POSTMARK_SERVER_TOKEN_SECRET_RESOURCE:-}" ]]; then
  env_vars+=(
    "POSTMARK_SERVER_TOKEN_SECRET_RESOURCE=${POSTMARK_SERVER_TOKEN_SECRET_RESOURCE}"
    "POSTMARK_SENDER_ADDRESS=${POSTMARK_SENDER_ADDRESS}"
  )
fi

# Optional: the domain check file Google's Connected Apps platform reads at
# /.well-known/google-connected-apps. Validation allows only a JSON object
# without the "|" that joins these settings.
if [[ -n "${PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE:-}" ]]; then
  env_vars+=(
    "PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE=${PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE}"
  )
fi

if [[ -n "${OLD_SIMULATION_GATEWAY_URL:-}" ]]; then
  env_vars+=("OLD_SIMULATION_GATEWAY_URL=${OLD_SIMULATION_GATEWAY_URL}")
fi
if [[ -n "${SIMULATION_ENTRYPOINT_URL:-}" ]]; then
  env_vars+=("SIMULATION_ENTRYPOINT_URL=${SIMULATION_ENTRYPOINT_URL}")
fi
if [[ -n "${POLICYENGINE_API_STARTUP_WARMUP:-}" ]]; then
  env_vars+=(
    "POLICYENGINE_API_STARTUP_WARMUP=${POLICYENGINE_API_STARTUP_WARMUP}"
  )
fi

secret_vars=(
  "POLICYENGINE_DB_PASSWORD=${CLOUD_RUN_POLICYENGINE_DB_PASSWORD_SECRET}"
  "OPENAI_API_KEY=${CLOUD_RUN_OPENAI_API_KEY_SECRET}"
  # PolicyEngine Core reads HUGGING_FACE_TOKEN. The stored credential and every
  # deployment input use the purpose-specific PE_UK_PRIVATE_HF_READ_TOKEN name.
  "HUGGING_FACE_TOKEN=${CLOUD_RUN_PE_UK_PRIVATE_HF_READ_TOKEN_SECRET}"
  "RUNTIME_CACHE_URL=${CLOUD_RUN_RUNTIME_CACHE_URL_SECRET}"
  "RUNTIME_CACHE_CA_CERT=${CLOUD_RUN_RUNTIME_CACHE_CA_CERT_SECRET}"
)

set_env_vars="$(IFS='|'; echo "^|^${env_vars[*]}")"
set_secret_vars="$(IFS='|'; echo "^|^${secret_vars[*]}")"

cloud_run_run gcloud run deploy "${CLOUD_RUN_SERVICE}" \
  --project "${CLOUD_RUN_PROJECT}" \
  --region "${CLOUD_RUN_REGION}" \
  --platform managed \
  --image "${CLOUD_RUN_IMAGE_URI}" \
  --tag "${CLOUD_RUN_TAG}" \
  --no-traffic \
  --execution-environment gen2 \
  --network "${CLOUD_RUN_VPC_NETWORK}" \
  --subnet "${CLOUD_RUN_VPC_SUBNET}" \
  --vpc-egress "${CLOUD_RUN_VPC_EGRESS}" \
  --service-account "${CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT}" \
  --set-cloudsql-instances "${POLICYENGINE_DB_INSTANCE_CONNECTION_NAME}" \
  --port "${CLOUD_RUN_PORT}" \
  --cpu "${CLOUD_RUN_CPU}" \
  --cpu-boost \
  --memory "${CLOUD_RUN_MEMORY}" \
  --timeout "${CLOUD_RUN_TIMEOUT}" \
  --min-instances "${CLOUD_RUN_MIN_INSTANCES}" \
  --min "${CLOUD_RUN_SERVICE_MIN_INSTANCES}" \
  --max-instances "${CLOUD_RUN_MAX_INSTANCES}" \
  --concurrency "${CLOUD_RUN_CONCURRENCY}" \
  --startup-probe "${CLOUD_RUN_STARTUP_PROBE}" \
  --set-env-vars "${set_env_vars}" \
  --set-secrets "${set_secret_vars}"
