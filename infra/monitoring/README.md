# Monitoring: alerts for the backend

Release conditions for the recipe service, as code. Applied by hand (not by CI), once per project
and after every change here:

```bash
PROJECT_ID=<gcp-project> NOTIFICATION_CHANNELS=projects/<gcp-project>/notificationChannels/<id> \
  make alerts
```

Find channel ids with `gcloud beta monitoring channels list --project <gcp-project>` (create an
email channel in Console → Monitoring → Alerting → Edit notification channels first). The script
is idempotent: policies are matched by display name and updated in place.

| Alert | Condition | Source |
|---|---|---|
| `5xx > 1%` | share of 5xx responses over 15 min > 1%, at least 20 requests | Cloud Run `request_count` |
| `p95 response > 15 s` | p95 latency > 15 s, held for 10 min | Cloud Run `request_latencies` |
| `frequent fallback` | > 20% of successful generations over 30 min answered by a fallback model, at least 10 generations | log-based metric `llm_generations` |

The fallback metric counts the `llm ok model=... fallback=true|false` log line written by
`backend/app/services/llm.py`. Changing that line's format breaks the alert; a unit test pins it.

The minimum-volume guards keep one failed request out of three from paging anyone; tune the
thresholds in the JSON files and re-run `make alerts`.
