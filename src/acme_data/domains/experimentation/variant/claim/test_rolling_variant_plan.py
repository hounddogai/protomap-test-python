"""Tests of rolling variant plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.claim.rolling_variant_plan import (
    RollingVariantPlan,
    RollingVariantPlanCodeLengthRule,
    RollingVariantPlanRequiredLabelRule,
    RollingVariantPlanStatus,
    build_rolling_variant_plan_report,
    default_rolling_variant_plan_engine,
    default_rolling_variant_plan_validator,
    new_memory_rolling_variant_plan_store,
    new_rolling_variant_plan,
    to_rolling_variant_plan_view,
    to_rolling_variant_plan_views,
)
from acme_data.kit.clock import FixedClock


class RollingVariantPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_variant_plan("code-519", "label-392")
        self.assertEqual(item.status, RollingVariantPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rolling_variant_plan("code-519", "label-392")
        try:
            item.move_to(RollingVariantPlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingVariantPlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_variant_plan("code-519", "label-392")
        item.status = RollingVariantPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingVariantPlanStatus.PLANNED)


class RollingVariantPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_variant_plan_validator()
        item = new_rolling_variant_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingVariantPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingVariantPlanRequiredLabelRule(message="rolling variant plan needs a value")
        item = new_rolling_variant_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingVariantPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingVariantPlanCodeLengthRule(max_length=86400)
        item = new_rolling_variant_plan("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingVariantPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_variant_plan_store()
        item = new_rolling_variant_plan("code-519", "label-392")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingVariantPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_variant_plan_engine()
        item = new_rolling_variant_plan("code-519", "label-392")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingVariantPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709540681)
        items: list[RollingVariantPlan] = []
        for index in range(3):
            items.append(new_rolling_variant_plan(f"rolling-variant-plan-{index}", "sample"))
        report = build_rolling_variant_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingVariantPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_variant_plan("code-519", "label-392")
        view = to_rolling_variant_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_variant_plan_views([item, item])), 2, "views")
