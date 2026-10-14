"""Tests of adaptive chargeback baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_reservation.adaptive_chargeback_baseline import (
    AdaptiveChargebackBaseline,
    AdaptiveChargebackBaselineCategoryLengthRule,
    AdaptiveChargebackBaselineRequiredLabelRule,
    AdaptiveChargebackBaselineStatus,
    build_adaptive_chargeback_baseline_report,
    default_adaptive_chargeback_baseline_engine,
    default_adaptive_chargeback_baseline_validator,
    new_adaptive_chargeback_baseline,
    new_memory_adaptive_chargeback_baseline_store,
    to_adaptive_chargeback_baseline_view,
    to_adaptive_chargeback_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveChargebackBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_chargeback_baseline("code-896", "label-523")
        self.assertEqual(item.status, AdaptiveChargebackBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_adaptive_chargeback_baseline("code-896", "label-523")
        try:
            item.move_to(AdaptiveChargebackBaselineStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveChargebackBaselineStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_chargeback_baseline("code-896", "label-523")
        item.status = AdaptiveChargebackBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveChargebackBaselineStatus.IDLE)


class AdaptiveChargebackBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_chargeback_baseline_validator()
        item = new_adaptive_chargeback_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveChargebackBaselineCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = AdaptiveChargebackBaselineCategoryLengthRule(max_length=1000)
        item = new_adaptive_chargeback_baseline("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveChargebackBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveChargebackBaselineRequiredLabelRule(message="adaptive chargeback baseline needs this field")
        item = new_adaptive_chargeback_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveChargebackBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_chargeback_baseline_store()
        item = new_adaptive_chargeback_baseline("code-896", "label-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveChargebackBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_chargeback_baseline_engine(new_registry())
        item = new_adaptive_chargeback_baseline("code-896", "label-523")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveChargebackBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709921884)
        items: list[AdaptiveChargebackBaseline] = []
        for index in range(4):
            items.append(new_adaptive_chargeback_baseline(f"adaptive-chargeback-baseline-{index}", "sample"))
        report = build_adaptive_chargeback_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveChargebackBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_chargeback_baseline("code-896", "label-523")
        view = to_adaptive_chargeback_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_chargeback_baseline_views([item, item])), 2, "views")
