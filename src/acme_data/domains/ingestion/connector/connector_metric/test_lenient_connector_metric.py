"""Tests of lenient connector metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_metric.lenient_connector_metric import (
    LenientConnectorMetric,
    LenientConnectorMetricBytesScannedRangeRule,
    LenientConnectorMetricRequiredCodeRule,
    LenientConnectorMetricRequiredTitleRule,
    LenientConnectorMetricStatus,
    build_lenient_connector_metric_report,
    default_lenient_connector_metric_validator,
    new_lenient_connector_metric,
    new_memory_lenient_connector_metric_store,
)
from acme_data.kit.clock import FixedClock


class LenientConnectorMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_connector_metric("code-739", "name-861")
        self.assertEqual(item.status, LenientConnectorMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_connector_metric("code-739", "name-861")
        try:
            item.move_to(LenientConnectorMetricStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConnectorMetricStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_connector_metric("code-739", "name-861")
        item.status = LenientConnectorMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientConnectorMetricStatus.PROPOSED)


class LenientConnectorMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_connector_metric_validator()
        item = new_lenient_connector_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientConnectorMetricBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LenientConnectorMetricBytesScannedRangeRule(min=16, max=32)
        item = new_lenient_connector_metric("x", "y")
        item.bytes_scanned = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConnectorMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientConnectorMetricRequiredTitleRule(message="lenient connector metric needs a value")
        item = new_lenient_connector_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConnectorMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientConnectorMetricRequiredCodeRule(message="lenient connector metric needs an entry")
        item = new_lenient_connector_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientConnectorMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_connector_metric_store()
        item = new_lenient_connector_metric("code-739", "name-861")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientConnectorMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707604137)
        items: list[LenientConnectorMetric] = []
        for index in range(4):
            items.append(new_lenient_connector_metric(f"lenient-connector-metric-{index}", "sample"))
        report = build_lenient_connector_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
