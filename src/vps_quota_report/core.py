"""Core parsing and reporting logic for vps-quota-report.

The tool reads the public data exposed by a Komari monitor panel:

* ``GET  /api/nodes``  -- node metadata: name, price, expiry and the
  traffic limit (amount + counting type) configured in the panel.
* ``POST /api/rpc2`` with method ``common:getNodesLatestStatus`` --
  the latest report per node, including cumulative upload/download
  counters and the online flag.

It merges the two, applies each node's traffic counting type
(``sum`` / ``max`` / ``min`` / ``up`` / ``down``), and reports how much
of the quota is used, how much is left, and how soon the node expires.

It can also verify the panel against an "expected" file.  That exists
because editing a traffic limit in a panel UI and seeing a success
message is not proof the value was stored; reading the node data back
and comparing it is.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

GIB = 1024 ** 3
TRAFFIC_TYPES = ("sum", "max", "min", "up", "down")


class QuotaReportError(RuntimeError):
    """Raised when panel data cannot be fetched or understood."""


@dataclass
class NodeReport:
    uuid: str
    name: str
    online: Optional[bool] = None
    group: str = ""
    region: str = ""
    price: Optional[float] = None
    currency: str = ""
    billing_cycle_days: Optional[int] = None
    auto_renewal: Optional[bool] = None
    expired_at: Optional[str] = None
    days_to_expiry: Optional[int] = None
    traffic_limit_bytes: int = 0
    traffic_limit_type: str = "max"
    upload_bytes: Optional[int] = None
    download_bytes: Optional[int] = None
    used_bytes: Optional[int] = None
    remaining_bytes: Optional[int] = None
    used_percent: Optional[float] = None
    last_report_at: Optional[str] = None
    status: str = "unknown"  # ok | warning | critical | offline | unknown
    mismatches: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Payload normalisation
# ---------------------------------------------------------------------------

def _unwrap(payload: Any) -> Any:
    """Strip the envelopes Komari (and JSON-RPC) wrap results in."""
    seen = 0
    while isinstance(payload, dict) and seen < 5:
        seen += 1
        if "result" in payload and isinstance(payload["result"], (dict, list)):
            payload = payload["result"]
            continue
        if "data" in payload and isinstance(payload["data"], (dict, list)):
            payload = payload["data"]
            continue
        break
    return payload


def parse_nodes(payload: Any) -> list[dict[str, Any]]:
    """Return node metadata dicts from any known /api/nodes shape."""
    payload = _unwrap(payload)
    if isinstance(payload, list):
        return [n for n in payload if isinstance(n, dict)]
    if isinstance(payload, dict):
        # {uuid: node, ...}
        nodes = []
        for key, value in payload.items():
            if isinstance(value, dict):
                node = dict(value)
                node.setdefault("uuid", key)
                nodes.append(node)
        if nodes:
            return nodes
        if payload.get("uuid") or payload.get("name"):
            return [payload]
    raise QuotaReportError("could not find a node list in the panel response")


def parse_status(payload: Any) -> dict[str, dict[str, Any]]:
    """Return latest-status dicts keyed by node uuid."""
    payload = _unwrap(payload)
    result: dict[str, dict[str, Any]] = {}
    if isinstance(payload, dict):
        # Either {uuid: status} or a single status record.
        if payload.get("client") or payload.get("uuid"):
            key = str(payload.get("client") or payload.get("uuid"))
            result[key] = payload
            return result
        for key, value in payload.items():
            if isinstance(value, dict):
                result[str(key)] = value
        return result
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                key = item.get("client") or item.get("uuid")
                if key:
                    result[str(key)] = item
        return result
    return result


# ---------------------------------------------------------------------------
# Field helpers
# ---------------------------------------------------------------------------

def _as_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_datetime(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def counted_usage(upload: int, download: int, traffic_type: str) -> int:
    """Bytes that count against the quota for a counting type."""
    kind = (traffic_type or "max").lower()
    if kind == "sum":
        return upload + download
    if kind == "min":
        return min(upload, download)
    if kind == "up":
        return upload
    if kind == "down":
        return download
    return max(upload, download)  # "max" and anything unrecognised


def human_bytes(value: Optional[int]) -> str:
    if value is None:
        return "-"
    sign = "-" if value < 0 else ""
    amount = abs(float(value))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if amount < 1024 or unit == "PiB":
            if unit == "B":
                return f"{sign}{int(amount)} B"
            return f"{sign}{amount:.2f} {unit}"
        amount /= 1024
    return f"{sign}{amount:.2f} PiB"


# ---------------------------------------------------------------------------
# Expected-value verification
# ---------------------------------------------------------------------------

def _expected_index(expected: Any) -> dict[str, dict[str, Any]]:
    """Index an expected file by uuid, falling back to name."""
    payload = _unwrap(expected)
    entries: Iterable[dict[str, Any]]
    if isinstance(payload, dict) and not (
        payload.get("uuid") or payload.get("name")
    ):
        entries = []
        for key, value in payload.items():
            if isinstance(value, dict):
                entry = dict(value)
                entry.setdefault("uuid", key)
                entries.append(entry)
    elif isinstance(payload, list):
        entries = [e for e in payload if isinstance(e, dict)]
    elif isinstance(payload, dict):
        entries = [payload]
    else:
        raise QuotaReportError("expected file must be a JSON list or object")

    index: dict[str, dict[str, Any]] = {}
    for entry in entries:
        for key in (entry.get("uuid"), entry.get("name")):
            if key:
                index.setdefault(str(key), entry)
    return index


def _check_expected(report: NodeReport, expected: dict[str, Any]) -> None:
    def mismatch(field_name: str, want: Any, got: Any) -> None:
        report.mismatches.append(f"{field_name}: expected {want}, panel shows {got}")

    want_bytes = _as_int(expected.get("traffic_limit_bytes"))
    if want_bytes is None and expected.get("traffic_limit_gib") is not None:
        gib = _as_float(expected.get("traffic_limit_gib"))
        want_bytes = int(gib * GIB) if gib is not None else None
    if want_bytes is not None and want_bytes != report.traffic_limit_bytes:
        mismatch(
            "traffic_limit",
            human_bytes(want_bytes),
            human_bytes(report.traffic_limit_bytes),
        )

    want_type = expected.get("traffic_limit_type")
    if want_type and str(want_type).lower() != report.traffic_limit_type:
        mismatch("traffic_limit_type", want_type, report.traffic_limit_type)

    want_expiry = expected.get("expired_at") or expected.get("expiry")
    if want_expiry:
        want_day = str(want_expiry)[:10]
        got_day = (report.expired_at or "")[:10] or "unset"
        if want_day != got_day:
            mismatch("expired_at", want_day, got_day)

    want_price = _as_float(expected.get("price"))
    if want_price is not None:
        if report.price is None or abs(report.price - want_price) > 1e-9:
            mismatch("price", want_price, report.price)

    want_currency = expected.get("currency")
    if want_currency and str(want_currency) != report.currency:
        mismatch("currency", want_currency, report.currency or "unset")

    if "auto_renewal" in expected:
        want_auto = bool(expected["auto_renewal"])
        if report.auto_renewal is not want_auto:
            mismatch("auto_renewal", want_auto, report.auto_renewal)


# ---------------------------------------------------------------------------
# Report building
# ---------------------------------------------------------------------------

def build_reports(
    nodes_payload: Any,
    status_payload: Any = None,
    expected: Any = None,
    *,
    warn_percent: float = 80.0,
    critical_percent: float = 95.0,
    expiry_warn_days: int = 7,
    now: Optional[datetime] = None,
) -> list[NodeReport]:
    now = now or datetime.now(timezone.utc)
    nodes = parse_nodes(nodes_payload)
    statuses = parse_status(status_payload) if status_payload is not None else {}
    expected_index = _expected_index(expected) if expected is not None else {}

    reports: list[NodeReport] = []
    for node in nodes:
        uuid = str(node.get("uuid") or "")
        name = str(node.get("name") or uuid or "unnamed")
        status = statuses.get(uuid, {})

        upload = _as_int(
            status.get("net_total_up", node.get("net_total_up"))
        )
        download = _as_int(
            status.get("net_total_down", node.get("net_total_down"))
        )
        # Some panels/agents name the counters traffic_up/traffic_down.
        if upload is None:
            upload = _as_int(status.get("traffic_up", node.get("traffic_up")))
        if download is None:
            download = _as_int(
                status.get("traffic_down", node.get("traffic_down"))
            )

        traffic_type = str(node.get("traffic_limit_type") or "max").lower()
        if traffic_type not in TRAFFIC_TYPES:
            traffic_type = "max"
        limit = _as_int(node.get("traffic_limit")) or 0

        expired_raw = node.get("expired_at") or node.get("expiry")
        expired = parse_datetime(expired_raw)
        days_to_expiry = None
        if expired is not None:
            days_to_expiry = (expired.date() - now.date()).days

        online = status.get("online")
        if online is not None:
            online = bool(online)

        report = NodeReport(
            uuid=uuid,
            name=name,
            online=online,
            group=str(node.get("group") or ""),
            region=str(node.get("region") or ""),
            price=_as_float(node.get("price")),
            currency=str(node.get("currency") or ""),
            billing_cycle_days=_as_int(node.get("billing_cycle")),
            auto_renewal=(
                bool(node["auto_renewal"]) if "auto_renewal" in node else None
            ),
            expired_at=str(expired_raw) if expired_raw else None,
            days_to_expiry=days_to_expiry,
            traffic_limit_bytes=limit,
            traffic_limit_type=traffic_type,
            upload_bytes=upload,
            download_bytes=download,
            last_report_at=(
                str(status.get("time")) if status.get("time") else None
            ),
        )

        if upload is not None and download is not None:
            report.used_bytes = counted_usage(upload, download, traffic_type)
            if limit > 0:
                report.remaining_bytes = limit - report.used_bytes
                report.used_percent = report.used_bytes / limit * 100.0

        # Status: offline wins, then quota pressure, then near expiry.
        if online is False:
            report.status = "offline"
        elif report.used_percent is not None and report.used_percent >= critical_percent:
            report.status = "critical"
        elif report.used_percent is not None and report.used_percent >= warn_percent:
            report.status = "warning"
        elif days_to_expiry is not None and days_to_expiry < 0:
            report.status = "critical"
        elif days_to_expiry is not None and days_to_expiry <= expiry_warn_days:
            report.status = "warning"
        elif upload is None and download is None:
            report.status = "unknown"
        else:
            report.status = "ok"

        entry = expected_index.get(uuid) or expected_index.get(name)
        if entry is not None:
            _check_expected(report, entry)

        reports.append(report)

    # Most urgent first: highest quota use, then soonest expiry.
    reports.sort(
        key=lambda r: (
            -(r.used_percent if r.used_percent is not None else -1),
            r.days_to_expiry if r.days_to_expiry is not None else 10**9,
            r.name,
        )
    )
    return reports


def summarise(reports: list[NodeReport]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for report in reports:
        counts[report.status] = counts.get(report.status, 0) + 1
    return {
        "nodes": len(reports),
        "online": sum(1 for r in reports if r.online),
        "offline": sum(1 for r in reports if r.online is False),
        "status_counts": counts,
        "mismatches": sum(len(r.mismatches) for r in reports),
        "total_limit_bytes": sum(r.traffic_limit_bytes for r in reports),
        "total_used_bytes": sum(r.used_bytes or 0 for r in reports),
    }


# ---------------------------------------------------------------------------
# Fetching from a panel
# ---------------------------------------------------------------------------

def _request_json(url: str, *, data: Optional[bytes] = None, timeout: float = 15.0) -> Any:
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "vps-quota-report/0.1",
        },
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        raise QuotaReportError(
            f"{url} returned HTTP {exc.code}. If the panel is in private "
            "site mode, its public API is not reachable without login."
        ) from exc
    except urllib.error.URLError as exc:
        raise QuotaReportError(f"could not reach {url}: {exc.reason}") from exc
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise QuotaReportError(f"{url} did not return JSON") from exc


def fetch_panel(panel_url: str, *, timeout: float = 15.0) -> tuple[Any, Any]:
    """Fetch (nodes, latest status) from a Komari panel base URL."""
    base = panel_url.rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise QuotaReportError("panel URL must start with http:// or https://")
    nodes = _request_json(f"{base}/api/nodes", timeout=timeout)
    rpc_body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "common:getNodesLatestStatus",
            "params": {},
        }
    ).encode("utf-8")
    status = _request_json(f"{base}/api/rpc2", data=rpc_body, timeout=timeout)
    if isinstance(status, dict) and status.get("error"):
        # Node metadata alone is still useful; usage will show as unknown.
        status = {}
    return nodes, status
