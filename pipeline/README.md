# Dashboard refresh recovery

The public site is deployed from `main`. This directory contains code and public
methodology only. Do not commit workbooks, keys, cookies, browser captures, raw
exports, or screenshots. Keep them outside the checkout. Review generated JSON
before publishing only `data/dashboard.json`. The existing schedule is paused.

## Replay the existing tracker offline

Install `requirements.txt` in a Python environment. Run from repository root:

```sh
python pipeline/export_dashboard_data.py /private/tracker.xlsx \
  pipeline/dashboard_config.json data/dashboard.json /private/candidate.json
python -m unittest discover -s pipeline -v
```

The old public JSON preserves published timeline and episode history verbatim;
the exporter rebuilds latest videos and aggregates from the workbook and appends
new history after the prior public cutoff. Never silently rebase old chart
points on a different method. With the Dec. 12 tracker and public JSON, use
`--generated-at 2026-12-12T09:29:22-06:00` for exact parsed-JSON equality.
The exporter reads the tracker; it does not write a replacement workbook.

## Stage a new refresh (private only until publication checks pass)

The [YouTube Data API](https://developers.google.com/youtube/v3/docs/videos/list)
adapter reads public statistics for known videos, plus newly identified IDs
from an optional reviewed text list. Use an API-restricted key supplied via the
runner's approved secret store as `YOUTUBE_DATA_API_KEY`. Do not paste a key in a
command, PR, or chat. No automatic uploads discovery is enabled.

```sh
python pipeline/collect_youtube.py data/dashboard.json /private/youtube.csv
python pipeline/stage_metrics.py data/dashboard.json /private/candidate.json \
  /private/youtube.csv --as-of 2026-12-16T14:13:00+00:00
```

The timestamp is illustrative; supply the actual observation time with offset.
14:13 UTC on December 16, 2026 is 08:13 at UTC−06 in Edmonton. The runner
checks its installed IANA time-zone data and fails closed if it still uses the
old winter offset; update the runner before continuing.
Use raw integer public counts only. For TikTok, X, Instagram or Facebook, supply
an approved source/export converted to the same header
`platform,video_id,views,likes,comments`. Columns may be blank when not
observed. Blank means keep previous value; observed 0 is zero. Do not label
Facebook rounded grid views as exact background views, or X impressions as
plays. If a platform did not run, keep its prior values and don't claim it
refreshed. The included collector batches YouTube stats only; platform logins,
all-platform discovery, official connectors/browser exports, and producing or
rotating the Drive workbook are separate from this patch.

For new IDs supply `--catalog /private/new.csv` with exactly the reviewed new
rows and this header:
`platform,video_id,url,title,posted,content_series,episode_key,episode_name`.
Use YYYY-MM-DD dates, a known category, and the existing episode key and name
when the video is another platform copy. Only Interpreting Interpreter requires
an episode key/name. Report ambiguous matches for review; do not guess.

Before the first publish: record per-platform observations, check differences
against the prior public snapshot, verify episode links and the two CSV
downloads in a local Pages preview, then use a separate data-only PR. No
automatic commits, deployments, credential migration or scheduling.
The candidate command prints observation coverage by platform and metric.
The current UI still displays one global collection time, so do not publish
a partial candidate until charts and CSV documentation distinguish newly
observed and retained values. Before extending the public cross-platform
YouTube history with API data, verify the project's retention and aggregation
arrangements against the applicable YouTube API policies. No historical
records are altered by this review. Establish
a single writer and agree on what's acceptable when a platform is unavailable
before resuming the schedule. If a published data refresh needs rollback, use a
normal revert PR to restore the last good public JSON.
