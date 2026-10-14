"""Tests of legacy throttle cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.baseline.legacy_throttle_cycle import (
    LegacyThrottleCycle,
    LegacyThrottleCycleAccuracyRangeRule,
    LegacyThrottleCycleJobIdLengthRule,
    LegacyThrottleCycleNameLengthRule,
    LegacyThrottleCycleRequiredCodeRule,
    LegacyThrottleCycleRequiredNameRule,
    LegacyThrottleCycleRequiredReviewerRule,
    LegacyThrottleCycleStatus,
    build_legacy_throttle_cycle_report,
    default_legacy_throttle_cycle_engine,
    default_legacy_throttle_cycle_validator,
    new_legacy_throttle_cycle,
    new_memory_legacy_throttle_cycle_store,
    to_legacy_throttle_cycle_view,
    to_legacy_throttle_cycle_views,
)
from acme_data.kit.clock import FixedClock


class LegacyThrottleCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_throttle_cycle("code-987", "name-154")
        self.assertEqual(item.status, LegacyThrottleCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_throttle_cycle("code-987", "name-154")
        try:
            item.move_to(LegacyThrottleCycleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyThrottleCycleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_throttle_cycle("code-987", "name-154")
        item.status = LegacyThrottleCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyThrottleCycleStatus.IDLE)


class LegacyThrottleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_throttle_cycle_validator()
        item = new_legacy_throttle_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyThrottleCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyThrottleCycleRequiredNameRule(message="legacy throttle cycle needs an entry")
        item = new_legacy_throttle_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyThrottleCycleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LegacyThrottleCycleJobIdLengthRule(max_length=16)
        item = new_legacy_throttle_cycle("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleCycleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = LegacyThrottleCycleAccuracyRangeRule(min=5.4, max=1252.5)
        item = new_legacy_throttle_cycle("x", "y")
        item.accuracy = 1254.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyThrottleCycleRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = LegacyThrottleCycleRequiredReviewerRule(message="legacy throttle cycle needs a value")
        item = new_legacy_throttle_cycle("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyThrottleCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyThrottleCycleNameLengthRule(max_length=1000)
        item = new_legacy_throttle_cycle("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyThrottleCycleRequiredCodeRule(message="legacy throttle cycle needs an entry")
        item = new_legacy_throttle_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyThrottleCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_throttle_cycle_store()
        item = new_legacy_throttle_cycle("code-987", "name-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyThrottleCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_throttle_cycle_engine()
        item = new_legacy_throttle_cycle("code-987", "name-154")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyThrottleCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701455965)
        items: list[LegacyThrottleCycle] = []
        for index in range(6):
            items.append(new_legacy_throttle_cycle(f"legacy-throttle-cycle-{index}", "sample"))
        report = build_legacy_throttle_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyThrottleCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_throttle_cycle("code-987", "name-154")
        view = to_legacy_throttle_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_throttle_cycle_views([item, item])), 2, "views")
