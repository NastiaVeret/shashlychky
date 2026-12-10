#!/usr/bin/env bash
# Create or update the backend's log-based metric and alert policies in Cloud Monitoring.
# Idempotent: policies are matched by display name and updated in place.
#
#   PROJECT_ID=my-project NOTIFICATION_CHANNELS=projects/my-project/notificationChannels/123 \
#     infra/monitoring/apply.sh
#
# NOTIFICATION_CHANNELS: comma-separated channel ids (`gcloud beta monitoring channels list`).
# Without it the policies are created but notify nobody (still visible in the console).
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID}"
CHANNELS="${NOTIFICATION_CHANNELS:-}"
DIR="$(cd "$(dirname "$0")" && pwd)"
METRIC=llm_generations

if gcloud logging metrics describe "$METRIC" --project "$PROJECT_ID" >/dev/null 2>&1; then
  gcloud logging metrics update "$METRIC" --project "$PROJECT_ID" \
    --config-from-file "$DIR/llm-generations-metric.yaml" --quiet
else
  gcloud logging metrics create "$METRIC" --project "$PROJECT_ID" \
    --config-from-file "$DIR/llm-generations-metric.yaml" --quiet
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

for file in "$DIR"/alert-*.json; do
  # The notification channels go into the policy body: one file works for create and update.
  policy="$TMP/$(basename "$file")"
  name="$(python3 - "$file" "$policy" "$CHANNELS" <<'PY'
import json, sys
src, dst, channels = sys.argv[1:4]
policy = json.load(open(src))
policy["notificationChannels"] = [c.strip() for c in channels.split(",") if c.strip()]
json.dump(policy, open(dst, "w"))
print(policy["displayName"])
PY
)"
  existing="$(gcloud monitoring policies list --project "$PROJECT_ID" \
    --filter "displayName=\"$name\"" --format 'value(name)' | head -n1)"
  if [[ -n "$existing" ]]; then
    gcloud monitoring policies update "$existing" --project "$PROJECT_ID" \
      --policy-from-file "$policy" --quiet
    echo "updated: $name"
  else
    gcloud monitoring policies create --project "$PROJECT_ID" --policy-from-file "$policy" --quiet
    echo "created: $name"
  fi
done
