# Deployment and upstream updates

## Run the web service

The service runs on the author's machine under the Process Manager entry `vlrggapi.rispng.tv`, from this checkout on `dbless`. Restart the entry to run new code:

```powershell
procman restart vlrggapi.rispng.tv
procman logs vlrggapi.rispng.tv
```

The entry runs the application with one Uvicorn worker, for example `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port $PORT --workers 1`, after `uv sync --frozen --no-dev`. Python and uv versions come from `mise.toml`. `/health` is public and returns `{"status":"ok"}` after the application starts.

The default installation serves the scraping API without PostgreSQL, Redis, Firebase, or API credentials. Leave `ENABLE_DATABASE`, `ENABLE_CACHE`, `ENABLE_ID_MAPPING`, and `ENABLE_LIVE_PUSH` disabled. Match starts are converted to UTC. Keep `DETECT_SOURCE_TIMEZONE=true` so the service detects the zone VLR renders for its outbound location. A detail request calibrates rendered-only lists, moving on to another listed match when a tentative one shows no clock, and all endpoints share that observation for the HTTP client's lifetime. Machine timestamps need no calibration. If VLR provides no usable source-zone evidence, the affected request fails instead of returning guessed timestamps.

For a verified manual source zone, set `DETECT_SOURCE_TIMEZONE=false` and `TIMEZONE` to its IANA name, such as `Asia/Singapore`. `TIMEZONE` describes VLR's rendered source clock rather than a calendar subscriber's display zone. With detection disabled, the default is `America/New_York`. Compare a known list match with its detail start after deployment before relying on a manual override.

The shared HTTP client spaces VLR request starts by `VLR_REQUEST_INTERVAL_SECONDS`, which defaults to one second. Concurrent requests to different API endpoints use the same pacing within the single worker. Additional worker processes or service instances each have their own pacing. This courtesy setting does not establish a permitted VLR request rate.

Optional database, push, and agent features require their corresponding extras and configuration as described in the README.

## Upstream synchronisation

`master` mirrors `akhilnarang/vlrgg-scraper:master`. Keep deployment changes on `dbless`. Fork maintenance runs centrally outside this repository. It integrates upstream into `dbless`, verifies the scraper and calendar together, updates the upstream mirror, restarts the Process Manager entries, and checks `https://vlrggapi.rispng.tv` and `https://vlrggics.rispng.tv` after publication.

## Optional Redis deployments

The default service does not cache responses in Redis. Before updating a separate deployment that enables Redis caching, compare its cached models with the deployed version and purge that deployment's application cache if the schema changed. See [Caching](caching.md) for the affected keys.
