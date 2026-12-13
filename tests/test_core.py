import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from vps_quota_report.cli import main, render_markdown, render_table
from vps_quota_report.core import (
    GIB,
    build_reports,
    counted_usage,
    human_bytes,
    parse_nodes,
    parse_status,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


class CountingTest(unittest.TestCase):
    def test_all_traffic_types(self):
        self.assertEqual(counted_usage(30, 50, "sum"), 80)
        self.assertEqual(counted_usage(30, 50, "max"), 50)
        self.assertEqual(counted_usage(30, 50, "min"), 30)
        self.assertEqual(counted_usage(30, 50, "up"), 30)
        self.assertEqual(counted_usage(30, 50, "down"), 50)
        self.assertEqual(counted_usage(30, 50, "bogus"), 50)

    def test_human_bytes(self):
        self.assertEqual(human_bytes(None), "-")
        self.assertEqual(human_bytes(0), "0 B")
        self.assertEqual(human_bytes(200 * GIB), "200.00 GiB")
        self.assertEqual(human_bytes(-5 * GIB), "-5.00 GiB")


class ParsingTest(unittest.TestCase):
    def test_envelopes(self):
        nodes = parse_nodes(load("nodes.json"))
        self.assertEqual(len(nodes), 3)
        status = parse_status(load("status.json"))
        self.assertEqual(len(status), 3)

    def test_uuid_keyed_nodes(self):
        payload = {"abc": {"name": "node-a", "traffic_limit": 10}}
        nodes = parse_nodes(payload)
        self.assertEqual(nodes[0]["uuid"], "abc")


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.reports = build_reports(
            load("nodes.json"),
            load("status.json"),
            load("expected.json"),
            now=NOW,
        )
        self.by_name = {r.name: r for r in self.reports}

    def test_sum_node(self):
        node = self.by_name["frankfurt-1"]
        self.assertEqual(node.used_bytes, 80 * GIB)
        self.assertEqual(node.remaining_bytes, 120 * GIB)
        self.assertAlmostEqual(node.used_percent, 40.0)
        self.assertEqual(node.status, "ok")
        self.assertEqual(node.mismatches, [])
        self.assertEqual(node.days_to_expiry, 20)

    def test_max_node_is_critical_and_mismatched(self):
        node = self.by_name["los-angeles-1"]
        self.assertEqual(node.used_bytes, 190 * GIB)
        self.assertAlmostEqual(node.used_percent, 95.0)
        self.assertEqual(node.status, "critical")
        # The example expected file says "sum"; the panel says "max".
        self.assertEqual(len(node.mismatches), 1)
        self.assertIn("traffic_limit_type", node.mismatches[0])

    def test_offline_unset_limit(self):
        node = self.by_name["tokyo-1"]
        self.assertEqual(node.status, "offline")
        self.assertIsNone(node.used_percent)
        self.assertIsNone(node.remaining_bytes)

    def test_sorted_most_urgent_first(self):
        self.assertEqual(self.reports[0].name, "los-angeles-1")

    def test_renderers(self):
        table = render_table(self.reports)
        self.assertIn("frankfurt-1", table)
        self.assertIn("mismatches", table)
        markdown = render_markdown(self.reports)
        self.assertIn("| CRITICAL | los-angeles-1 |", markdown)


class CliTest(unittest.TestCase):
    def test_offline_files_and_fail_on_mismatch(self):
        code = main([
            "--nodes-file", str(EXAMPLES / "nodes.json"),
            "--status-file", str(EXAMPLES / "status.json"),
            "--expected", str(EXAMPLES / "expected.json"),
            "--format", "json",
            "--fail-on", "mismatch",
        ])
        self.assertEqual(code, 2)

    def test_no_source_is_an_error(self):
        self.assertEqual(main([]), 1)


if __name__ == "__main__":
    unittest.main()
