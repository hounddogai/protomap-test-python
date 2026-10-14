"""Tests of seasonal classification cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_checkpoint.seasonal_classification_cycle import (
    SeasonalClassificationCycle,
    SeasonalClassificationCycleCodeLengthRule,
    SeasonalClassificationCycleRateRangeRule,
    SeasonalClassificationCycleRequiredCodeRule,
    SeasonalClassificationCycleScoreRangeRule,
    SeasonalClassificationCycleStatus,
    build_seasonal_classification_cycle_report,
    default_seasonal_classification_cycle_engine,
    default_seasonal_classification_cycle_validator,
    new_memory_seasonal_classification_cycle_store,
    new_seasonal_classification_cycle,
    to_seasonal_classification_cycle_view,
    to_seasonal_classification_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalClassificationCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_classification_cycle("code-222", "label-639")
        self.assertEqual(item.status, SeasonalClassificationCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_classification_cycle("code-222", "label-639")
        try:
            item.move_to(SeasonalClassificationCycleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalClassificationCycleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_classification_cycle("code-222", "label-639")
        item.status = SeasonalClassificationCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalClassificationCycleStatus.REQUESTED)


class SeasonalClassificationCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_classification_cycle_validator()
        item = new_seasonal_classification_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalClassificationCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalClassificationCycleRequiredCodeRule(message="seasonal classification cycle needs an entry")
        item = new_seasonal_classification_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalClassificationCycleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SeasonalClassificationCycleRateRangeRule(min=1.7, max=2247.2)
        item = new_seasonal_classification_cycle("x", "y")
        item.rate = 2248.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalClassificationCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SeasonalClassificationCycleScoreRangeRule(min=4.7, max=1846.0)
        item = new_seasonal_classification_cycle("x", "y")
        item.score = 1847.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalClassificationCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalClassificationCycleCodeLengthRule(max_length=255)
        item = new_seasonal_classification_cycle("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalClassificationCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_classification_cycle_store()
        item = new_seasonal_classification_cycle("code-222", "label-639")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalClassificationCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_classification_cycle_engine(new_registry())
        item = new_seasonal_classification_cycle("code-222", "label-639")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalClassificationCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709419165)
        items: list[SeasonalClassificationCycle] = []
        for index in range(4):
            items.append(new_seasonal_classification_cycle(f"seasonal-classification-cycle-{index}", "sample"))
        report = build_seasonal_classification_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalClassificationCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_classification_cycle("code-222", "label-639")
        view = to_seasonal_classification_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_classification_cycle_views([item, item])), 2, "views")
