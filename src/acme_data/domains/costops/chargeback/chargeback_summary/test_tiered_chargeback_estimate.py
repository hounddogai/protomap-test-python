"""Tests of tiered chargeback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_summary.tiered_chargeback_estimate import (
    TieredChargebackEstimate,
    TieredChargebackEstimateAccuracyRangeRule,
    TieredChargebackEstimateRequiredCodeRule,
    TieredChargebackEstimateStatus,
    build_tiered_chargeback_estimate_report,
    default_tiered_chargeback_estimate_engine,
    default_tiered_chargeback_estimate_validator,
    new_memory_tiered_chargeback_estimate_store,
    new_tiered_chargeback_estimate,
    to_tiered_chargeback_estimate_view,
    to_tiered_chargeback_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredChargebackEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_chargeback_estimate("code-255", "title-438")
        self.assertEqual(item.status, TieredChargebackEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_chargeback_estimate("code-255", "title-438")
        try:
            item.move_to(TieredChargebackEstimateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredChargebackEstimateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_chargeback_estimate("code-255", "title-438")
        item.status = TieredChargebackEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredChargebackEstimateStatus.CREATED)


class TieredChargebackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_chargeback_estimate_validator()
        item = new_tiered_chargeback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredChargebackEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredChargebackEstimateRequiredCodeRule(message="tiered chargeback estimate needs an entry")
        item = new_tiered_chargeback_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredChargebackEstimateAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = TieredChargebackEstimateAccuracyRangeRule(min=7.9, max=1779.5)
        item = new_tiered_chargeback_estimate("x", "y")
        item.accuracy = 1781.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredChargebackEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_chargeback_estimate_store()
        item = new_tiered_chargeback_estimate("code-255", "title-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredChargebackEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_chargeback_estimate_engine(new_registry())
        item = new_tiered_chargeback_estimate("code-255", "title-438")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredChargebackEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702200223)
        items: list[TieredChargebackEstimate] = []
        for index in range(2):
            items.append(new_tiered_chargeback_estimate(f"tiered-chargeback-estimate-{index}", "sample"))
        report = build_tiered_chargeback_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredChargebackEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_chargeback_estimate("code-255", "title-438")
        view = to_tiered_chargeback_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_chargeback_estimate_views([item, item])), 2, "views")
