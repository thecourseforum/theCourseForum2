#!/usr/bin/env bash
# One-off on prod Fargate (same task def + network as the live ECS service).
#
# Needs python3 + aws CLIv2 (authenticate with 'aws sso login', e.g. AWS_PROFILE=prod-admin).
#
# Env: AWS_REGION, ECS_CLUSTER, ECS_SERVICE, ECS_CONTAINER_NAME, ECS_LOG_STREAM_PREFIX

set -euo pipefail

ECS_ENV="$(dirname "${BASH_SOURCE[0]}")/../iac/ecs.env"
ecs_default() { sed -n "s/^$1=//p" "$ECS_ENV"; }
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(ecs_default AWS_REGION)}}"
CLUSTER="${ECS_CLUSTER:-$(ecs_default ECS_CLUSTER)}"
SERVICE="${ECS_SERVICE:-$(ecs_default ECS_SERVICE)}"
CONTAINER="${ECS_CONTAINER_NAME:-$(ecs_default ECS_CONTAINER_NAME)}"

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 1
fi

read -r task_def_arn platform_version <<<"$(aws ecs describe-services \
  --cluster "$CLUSTER" --services "$SERVICE" --region "$REGION" \
  --query 'services[0].[taskDefinition, platformVersion]' --output text | tr -d '\r')" || true
if [[ "${task_def_arn:-}" != arn:* ]]; then
  echo "Service '$SERVICE' not found in cluster '$CLUSTER'" >&2
  exit 1
fi
network="$(aws ecs describe-services --cluster "$CLUSTER" --services "$SERVICE" --region "$REGION" \
  --query 'services[0].networkConfiguration' --output json)"

read -r LOG_GROUP log_prefix <<<"$(aws ecs describe-task-definition --task-definition "$task_def_arn" --region "$REGION" \
  --query "taskDefinition.containerDefinitions[?name=='${CONTAINER}'].logConfiguration.options | [0].[\"awslogs-group\", \"awslogs-stream-prefix\"]" \
  --output text | tr -d '\r')" || true
STREAM_PREFIX="${ECS_LOG_STREAM_PREFIX:-${log_prefix:-}}"
if [[ -z "${LOG_GROUP:-}" || "$LOG_GROUP" == "None" || -z "$STREAM_PREFIX" || "$STREAM_PREFIX" == "None" ]]; then
  echo "No awslogs group/stream prefix for container '$CONTAINER' in $task_def_arn" >&2
  exit 1
fi

overrides="$(python3 -c 'import json, sys
print(json.dumps({"containerOverrides": [{"name": sys.argv[1], "command": sys.argv[2:]}]}))' "$CONTAINER" "$@")"

run_args=(
  --cluster "$CLUSTER"
  --task-definition "$task_def_arn"
  --launch-type FARGATE
  --network-configuration "$network"
  --overrides "$overrides"
  --started-by ecs-run-command.sh
  --region "$REGION"
)
[[ -n "${platform_version:-}" && "$platform_version" != "None" ]] && run_args+=(--platform-version "$platform_version")

task_arn="$(aws ecs run-task "${run_args[@]}" \
  --query "tasks[0].taskArn || join(', ', failures[].reason)" --output text | tr -d '\r\n')"
if [[ "$task_arn" != arn:* ]]; then
  echo "run-task did not start a task: ${task_arn}" >&2
  exit 1
fi

stop_task() {
  trap - INT TERM
  echo "Stopping ${task_arn}..." >&2
  aws ecs stop-task --cluster "$CLUSTER" --task "$task_arn" --region "$REGION" \
    --reason "ecs-run-command.sh interrupted" >/dev/null || true
  exit 130
}
trap stop_task INT TERM

log_stream="${STREAM_PREFIX}/${CONTAINER}/${task_arn##*/}"

echo "$task_arn" >&2
echo "Tailing ${LOG_GROUP}/${log_stream}..." >&2

token=""
logs_readable=true
print_logs() {
  $logs_readable || return 0
  local out next
  while true; do
    local args=(--log-group-name "$LOG_GROUP" --log-stream-name "$log_stream" --start-from-head --region "$REGION" --output json)
    [[ -n "$token" ]] && args+=(--next-token "$token")
    if ! out="$(aws logs get-log-events "${args[@]}" 2>&1)"; then
      [[ "$out" == *ResourceNotFoundException* ]] && return 0
      echo "Cannot read logs from ${LOG_GROUP}/${log_stream}: $out" >&2
      logs_readable=false
      return 0
    fi
    {
      read -r next
      cat
    } < <(printf '%s' "$out" | python3 -c 'import json, sys
r = json.load(sys.stdin)
print(r["nextForwardToken"])
for e in r["events"]:
    print(e["message"])')
    [[ "$next" == "$token" ]] && return 0
    token="$next"
  done
}

while true; do
  status="$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task_arn" --region "$REGION" \
    --query 'tasks[0].lastStatus' --output text | tr -d '\r\n')"
  print_logs
  [[ "$status" == STOPPED ]] && break
  sleep 5
done
sleep 5
print_logs

read -r exit_code reason <<<"$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task_arn" --region "$REGION" \
  --query "tasks[0].[containers[?name=='${CONTAINER}'].exitCode | [0], stoppedReason]" --output text | tr -d '\r')" || true
if [[ "${exit_code:-}" != "0" ]]; then
  echo "Task failed with exit code ${exit_code:-unknown}: ${reason:-}" >&2
  [[ "${exit_code:-}" =~ ^[0-9]+$ ]] && exit "$exit_code"
  exit 1
fi
