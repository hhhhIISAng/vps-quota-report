# Changelog

## 0.1.0 — 2026-12-13

- First release.
- Reads a Komari panel's public `/api/nodes` metadata and
  `common:getNodesLatestStatus` counters, merges them per node, and
  reports counted quota usage (`sum`/`max`/`min`/`up`/`down`), remaining
  traffic, price, expiry and online state.
- Table, Markdown and JSON output; `--fail-on` exit codes for cron/CI.
- `--expected` verification: compares traffic limit amount and type,
  expiry, price, currency and auto-renewal against the panel and reports
  mismatches.
- Offline mode from saved API responses, with fictional examples.
