# vps-quota-report

Traffic quota and expiry report for a fleet of small VPS monitored with
[Komari](https://github.com/komari-monitor/komari).

If you run a handful of cheap NAT VPS, each with its own monthly traffic
allowance, price and expiry date, the panel alone does not answer the
questions you actually ask every week:

- Which node is about to run out of traffic?
- Which node expires next, and is auto-renewal on?
- Did the traffic limit I edited in the panel really get saved, with the
  right amount **and** the right counting type (`sum` vs `max`)?

`vps-quota-report` reads the panel's public API (`GET /api/nodes` plus
the `common:getNodesLatestStatus` RPC), merges node metadata with the
latest upload/download counters, applies each node's counting type, and
prints one sorted report. With an *expected* file it also verifies the
panel against the values you intended to set, and reports every
mismatch — because an API "success" response is not proof a limit was
stored; reading the node data back is.

No third-party dependencies. Python 3.9+.

## Usage

```bash
pip install .

# Live panel (public API, no login unless the panel is in private mode)
vps-quota-report --panel https://monitor.example.com

# Markdown, e.g. for a daily note or a chat message
vps-quota-report --panel https://monitor.example.com --format markdown

# JSON for scripts, and fail (exit 2) if any node is critical/offline
vps-quota-report --panel https://monitor.example.com \
    --format json --fail-on critical

# Verify the panel against the values you meant to configure
vps-quota-report --panel https://monitor.example.com \
    --expected expected.json --fail-on mismatch
```

Without installing:

```bash
PYTHONPATH=src python3 -m vps_quota_report --panel https://monitor.example.com
```

Offline / testing with saved API responses (see `examples/`):

```bash
vps-quota-report \
    --nodes-file examples/nodes.json \
    --status-file examples/status.json \
    --expected examples/expected.json
```

Example output:

```text
STATUS    NODE           USED        LIMIT       LEFT        USE%   TYPE  PRICE  EXPIRES
--------  -------------  ----------  ----------  ----------  -----  ----  -----  -----------------
CRITICAL  los-angeles-1  190.00 GiB  200.00 GiB  10.00 GiB   95.0%  max   $0.7   2027-01-07 (25d)
OK        frankfurt-1    80.00 GiB   200.00 GiB  120.00 GiB  40.0%  sum   $1     2027-01-02 (20d)
OFFLINE   tokyo-1        3.00 GiB    unset       -           -      sum   $0.35  2027-01-11 (29d)
  ! los-angeles-1: traffic_limit_type: expected sum, panel shows max

3 nodes, 2 online, 1 offline, 1 mismatches; total used 273.00 GiB of 400.00 GiB configured limits
```

(The example expected file deliberately disagrees with the example panel
on one counting type, to show what a mismatch looks like.)

## How counting works

Komari stores a traffic limit in bytes and a counting type per node.
The counted usage is:

| Type   | Counted bytes        |
|--------|----------------------|
| `sum`  | upload + download    |
| `max`  | max(upload, download)|
| `min`  | min(upload, download)|
| `up`   | upload only          |
| `down` | download only        |

A limit of `0` means "not set" in the panel and is reported as `unset`,
never as 0% used. Display names are shown as-is; identify nodes by
`uuid` in the expected file, because names get renamed and duplicated.

## Expected file format

A JSON list. Match nodes by `uuid` (preferred) or `name`. Every field
is optional; only the fields present are checked.

```json
[
  {
    "uuid": "11111111-1111-4111-8111-111111111111",
    "traffic_limit_gib": 200,
    "traffic_limit_type": "sum",
    "expired_at": "2027-01-02",
    "price": 1.0,
    "currency": "$",
    "auto_renewal": true
  }
]
```

`traffic_limit_bytes` is also accepted when you want an exact byte
value. Note `traffic_limit_gib` uses GiB (1024³ bytes), matching how
panel limits are normally entered.

## Options

| Option | Meaning |
|---|---|
| `--panel URL` | Komari panel base URL |
| `--nodes-file PATH` | saved `/api/nodes` response |
| `--status-file PATH` | saved `common:getNodesLatestStatus` response |
| `--expected PATH` | expected-values JSON for mismatch verification |
| `--format table\|markdown\|json` | output format (default `table`) |
| `--warn-percent N` | quota warning threshold (default 80) |
| `--critical-percent N` | quota critical threshold (default 95) |
| `--expiry-warn-days N` | warn when expiry is within N days (default 7) |
| `--fail-on never\|warning\|critical\|mismatch` | exit 2 on that condition |
| `--timeout SECONDS` | HTTP timeout (default 15) |

Exit codes: `0` ok, `1` fetch/parse error, `2` the `--fail-on`
condition was present. That makes it usable from cron or CI as a daily
quota/expiry check.

## Privacy

The tool only reads the panel's public endpoints and sends no
credentials. It prints what the panel already exposes publicly. If your
panel runs in private site mode, the public API is blocked and the tool
says so instead of asking for a password.

## 中文说明

给用 [Komari](https://github.com/komari-monitor/komari) 监控的一批小
VPS（比如 NAT 小鸡）做流量配额和到期报告：哪台流量快用完、哪台快到
期、面板里改的流量上限（金额和 `sum`/`max` 计算类型）到底有没有存
进去。工具只读面板公开接口，不需要登录（面板开了私有模式除外），无
第三方依赖，Python 3.9+。

```bash
pip install .
vps-quota-report --panel https://你的面板域名
# 核对面板里的限额/类型/到期日/价格和你预期的是否一致
vps-quota-report --panel https://你的面板域名 \
    --expected expected.json --fail-on mismatch
```

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT. See [LICENSE](LICENSE).
