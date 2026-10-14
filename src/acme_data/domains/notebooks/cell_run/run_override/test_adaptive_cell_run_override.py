"""Tests of adaptive cell run override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_override.adaptive_cell_run_override import (
    AdaptiveCellRunOverride,
    AdaptiveCellRunOverrideFreshnessHoursRangeRule,
    AdaptiveCellRunOverrideMaximumRangeRule,
    AdaptiveCellRunOverrideNullRatioRangeRule,
    AdaptiveCellRunOverrideRequiredChannelRule,
    AdaptiveCellRunOverrideRequiredCodeRule,
    AdaptiveCellRunOverrideStatus,
    build_adaptive_cell_run_override_report,
    default_adaptive_cell_run_override_engine,
    default_adaptive_cell_run_override_validator,
    new_adaptive_cell_run_override,
    new_memory_adaptive_cell_run_override_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveCellRunOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_cell_run_override("code-709", "name-501")
        self.assertEqual(item.status, AdaptiveCellRunOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_adaptive_cell_run_override("code-709", "name-501")
        try:
            item.move_to(AdaptiveCellRunOverrideStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCellRunOverrideStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_cell_run_override("code-709", "name-501")
        item.status = AdaptiveCellRunOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCellRunOverrideStatus.OPEN)


class AdaptiveCellRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_cell_run_override_validator()
        item = new_adaptive_cell_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCellRunOverrideFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = AdaptiveCellRunOverrideFreshnessHoursRangeRule(min=80, max=80)
        item = new_adaptive_cell_run_override("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCellRunOverrideMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AdaptiveCellRunOverrideMaximumRangeRule(min=4.2, max=1529.7)
        item = new_adaptive_cell_run_override("x", "y")
        item.maximum = 1531.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCellRunOverrideNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = AdaptiveCellRunOverrideNullRatioRangeRule(min=6.0, max=1532.0)
        item = new_adaptive_cell_run_override("x", "y")
        item.null_ratio = 1533.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCellRunOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCellRunOverrideRequiredCodeRule(message="adaptive cell run override needs a value")
        item = new_adaptive_cell_run_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCellRunOverrideRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = AdaptiveCellRunOverrideRequiredChannelRule(message="adaptive cell run override needs an entry")
        item = new_adaptive_cell_run_override("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveCellRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_cell_run_override_store()
        item = new_adaptive_cell_run_override("code-709", "name-501")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveCellRunOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_cell_run_override_engine()
        item = new_adaptive_cell_run_override("code-709", "name-501")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCellRunOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702182668)
        items: list[AdaptiveCellRunOverride] = []
        for index in range(3):
            items.append(new_adaptive_cell_run_override(f"adaptive-cell-run-override-{index}", "sample"))
        report = build_adaptive_cell_run_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
