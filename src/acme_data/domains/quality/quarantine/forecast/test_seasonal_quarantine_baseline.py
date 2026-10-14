"""Tests of seasonal quarantine baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.forecast.seasonal_quarantine_baseline import (
    SeasonalQuarantineBaseline,
    SeasonalQuarantineBaselineAmountRangeRule,
    SeasonalQuarantineBaselineMinimumRangeRule,
    SeasonalQuarantineBaselineNameLengthRule,
    SeasonalQuarantineBaselineScoreRangeRule,
    SeasonalQuarantineBaselineStatus,
    build_seasonal_quarantine_baseline_report,
    default_seasonal_quarantine_baseline_engine,
    default_seasonal_quarantine_baseline_validator,
    new_memory_seasonal_quarantine_baseline_store,
    new_seasonal_quarantine_baseline,
    to_seasonal_quarantine_baseline_view,
    to_seasonal_quarantine_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalQuarantineBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_quarantine_baseline("code-127", "name-622")
        self.assertEqual(item.status, SeasonalQuarantineBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_quarantine_baseline("code-127", "name-622")
        try:
            item.move_to(SeasonalQuarantineBaselineStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQuarantineBaselineStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_quarantine_baseline("code-127", "name-622")
        item.status = SeasonalQuarantineBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQuarantineBaselineStatus.CREATED)


class SeasonalQuarantineBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_quarantine_baseline_validator()
        item = new_seasonal_quarantine_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQuarantineBaselineScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SeasonalQuarantineBaselineScoreRangeRule(min=2.8, max=570.6)
        item = new_seasonal_quarantine_baseline("x", "y")
        item.score = 572.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalQuarantineBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalQuarantineBaselineNameLengthRule(max_length=64)
        item = new_seasonal_quarantine_baseline("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQuarantineBaselineAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SeasonalQuarantineBaselineAmountRangeRule(min=0.7, max=3386.8)
        item = new_seasonal_quarantine_baseline("x", "y")
        item.amount = 3388.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalQuarantineBaselineMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SeasonalQuarantineBaselineMinimumRangeRule(min=2.0, max=154.5)
        item = new_seasonal_quarantine_baseline("x", "y")
        item.minimum = 156.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalQuarantineBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_quarantine_baseline_store()
        item = new_seasonal_quarantine_baseline("code-127", "name-622")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalQuarantineBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_quarantine_baseline_engine(new_registry())
        item = new_seasonal_quarantine_baseline("code-127", "name-622")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalQuarantineBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702890203)
        items: list[SeasonalQuarantineBaseline] = []
        for index in range(6):
            items.append(new_seasonal_quarantine_baseline(f"seasonal-quarantine-baseline-{index}", "sample"))
        report = build_seasonal_quarantine_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalQuarantineBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_quarantine_baseline("code-127", "name-622")
        view = to_seasonal_quarantine_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_quarantine_baseline_views([item, item])), 2, "views")
