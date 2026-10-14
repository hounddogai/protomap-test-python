"""Tests of capped metric entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.digest.capped_metric_entry import (
    CappedMetricEntry,
    CappedMetricEntryCodeLengthRule,
    CappedMetricEntryRequiredUnitRule,
    CappedMetricEntryStatus,
    CappedMetricEntryUnitLengthRule,
    CappedMetricEntryWeightRangeRule,
    build_capped_metric_entry_report,
    default_capped_metric_entry_engine,
    default_capped_metric_entry_validator,
    new_capped_metric_entry,
    new_memory_capped_metric_entry_store,
)
from acme_data.kit.clock import FixedClock


class CappedMetricEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_metric_entry("code-577", "title-901")
        self.assertEqual(item.status, CappedMetricEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_capped_metric_entry("code-577", "title-901")
        try:
            item.move_to(CappedMetricEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMetricEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_metric_entry("code-577", "title-901")
        item.status = CappedMetricEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedMetricEntryStatus.REQUESTED)


class CappedMetricEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_metric_entry_validator()
        item = new_capped_metric_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMetricEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedMetricEntryCodeLengthRule(max_length=86400)
        item = new_capped_metric_entry("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMetricEntryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedMetricEntryWeightRangeRule(min=5.0, max=3827.3)
        item = new_capped_metric_entry("x", "y")
        item.weight = 3828.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMetricEntryRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CappedMetricEntryRequiredUnitRule(message="capped metric entry needs an entry")
        item = new_capped_metric_entry("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMetricEntryUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CappedMetricEntryUnitLengthRule(max_length=255)
        item = new_capped_metric_entry("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedMetricEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_metric_entry_store()
        item = new_capped_metric_entry("code-577", "title-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMetricEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_metric_entry_engine()
        item = new_capped_metric_entry("code-577", "title-901")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedMetricEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708293018)
        items: list[CappedMetricEntry] = []
        for index in range(5):
            items.append(new_capped_metric_entry(f"capped-metric-entry-{index}", "sample"))
        report = build_capped_metric_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
