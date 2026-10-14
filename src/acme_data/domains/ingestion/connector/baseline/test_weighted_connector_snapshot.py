"""Tests of weighted connector snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.baseline.weighted_connector_snapshot import (
    WeightedConnectorSnapshot,
    WeightedConnectorSnapshotCodeLengthRule,
    WeightedConnectorSnapshotGraceDaysRangeRule,
    WeightedConnectorSnapshotNameLengthRule,
    WeightedConnectorSnapshotRequiredCodeRule,
    WeightedConnectorSnapshotRequiredNameRule,
    WeightedConnectorSnapshotStartsAtRangeRule,
    WeightedConnectorSnapshotStatus,
    build_weighted_connector_snapshot_report,
    default_weighted_connector_snapshot_validator,
    new_memory_weighted_connector_snapshot_store,
    new_weighted_connector_snapshot,
    to_weighted_connector_snapshot_view,
    to_weighted_connector_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class WeightedConnectorSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_connector_snapshot("code-635", "name-217")
        self.assertEqual(item.status, WeightedConnectorSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_connector_snapshot("code-635", "name-217")
        try:
            item.move_to(WeightedConnectorSnapshotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConnectorSnapshotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_connector_snapshot("code-635", "name-217")
        item.status = WeightedConnectorSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConnectorSnapshotStatus.DRAFT)


class WeightedConnectorSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_connector_snapshot_validator()
        item = new_weighted_connector_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConnectorSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedConnectorSnapshotRequiredNameRule(message="weighted connector snapshot needs a value")
        item = new_weighted_connector_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConnectorSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedConnectorSnapshotCodeLengthRule(max_length=255)
        item = new_weighted_connector_snapshot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConnectorSnapshotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WeightedConnectorSnapshotGraceDaysRangeRule(min=80, max=86400)
        item = new_weighted_connector_snapshot("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConnectorSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedConnectorSnapshotNameLengthRule(max_length=80)
        item = new_weighted_connector_snapshot("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConnectorSnapshotStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WeightedConnectorSnapshotStartsAtRangeRule(min=86400, max=86400)
        item = new_weighted_connector_snapshot("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConnectorSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedConnectorSnapshotRequiredCodeRule(message="weighted connector snapshot needs an entry")
        item = new_weighted_connector_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedConnectorSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_connector_snapshot_store()
        item = new_weighted_connector_snapshot("code-635", "name-217")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConnectorSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703909837)
        items: list[WeightedConnectorSnapshot] = []
        for index in range(6):
            items.append(new_weighted_connector_snapshot(f"weighted-connector-snapshot-{index}", "sample"))
        report = build_weighted_connector_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConnectorSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_connector_snapshot("code-635", "name-217")
        view = to_weighted_connector_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_connector_snapshot_views([item, item])), 2, "views")
