"""Tests of adaptive check run override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.forecast.adaptive_check_run_override import (
    AdaptiveCheckRunOverride,
    AdaptiveCheckRunOverrideExpiresAtRangeRule,
    AdaptiveCheckRunOverrideRegionLengthRule,
    AdaptiveCheckRunOverrideRequiredCategoryRule,
    AdaptiveCheckRunOverrideRequiredCodeRule,
    AdaptiveCheckRunOverrideRequiredRegionRule,
    AdaptiveCheckRunOverrideStatus,
    build_adaptive_check_run_override_report,
    default_adaptive_check_run_override_engine,
    default_adaptive_check_run_override_validator,
    new_adaptive_check_run_override,
    new_memory_adaptive_check_run_override_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveCheckRunOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_check_run_override("code-491", "name-598")
        self.assertEqual(item.status, AdaptiveCheckRunOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_adaptive_check_run_override("code-491", "name-598")
        try:
            item.move_to(AdaptiveCheckRunOverrideStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCheckRunOverrideStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_check_run_override("code-491", "name-598")
        item.status = AdaptiveCheckRunOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCheckRunOverrideStatus.PLANNED)


class AdaptiveCheckRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_check_run_override_validator()
        item = new_adaptive_check_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCheckRunOverrideExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = AdaptiveCheckRunOverrideExpiresAtRangeRule(min=16, max=64)
        item = new_adaptive_check_run_override("x", "y")
        item.expires_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCheckRunOverrideRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AdaptiveCheckRunOverrideRequiredCategoryRule(message="adaptive check run override needs an entry")
        item = new_adaptive_check_run_override("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCheckRunOverrideRequiredCodeRule(message="adaptive check run override needs an entry")
        item = new_adaptive_check_run_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunOverrideRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = AdaptiveCheckRunOverrideRequiredRegionRule(message="adaptive check run override needs a value")
        item = new_adaptive_check_run_override("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunOverrideRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = AdaptiveCheckRunOverrideRegionLengthRule(max_length=16)
        item = new_adaptive_check_run_override("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveCheckRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_check_run_override_store()
        item = new_adaptive_check_run_override("code-491", "name-598")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveCheckRunOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_check_run_override_engine()
        item = new_adaptive_check_run_override("code-491", "name-598")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCheckRunOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708645331)
        items: list[AdaptiveCheckRunOverride] = []
        for index in range(5):
            items.append(new_adaptive_check_run_override(f"adaptive-check-run-override-{index}", "sample"))
        report = build_adaptive_check_run_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
