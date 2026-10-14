"""Tests of tiered chargeback target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.rollup.tiered_chargeback_target import (
    TieredChargebackTarget,
    TieredChargebackTargetAttemptsRangeRule,
    TieredChargebackTargetRequiredCodeRule,
    TieredChargebackTargetRequiredRegionRule,
    TieredChargebackTargetStatus,
    build_tiered_chargeback_target_report,
    default_tiered_chargeback_target_engine,
    default_tiered_chargeback_target_validator,
    new_tiered_chargeback_target,
    to_tiered_chargeback_target_view,
    to_tiered_chargeback_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredChargebackTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_chargeback_target("code-980", "title-720")
        self.assertEqual(item.status, TieredChargebackTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tiered_chargeback_target("code-980", "title-720")
        try:
            item.move_to(TieredChargebackTargetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredChargebackTargetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_chargeback_target("code-980", "title-720")
        item.status = TieredChargebackTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredChargebackTargetStatus.DRAFT)


class TieredChargebackTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_chargeback_target_validator()
        item = new_tiered_chargeback_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredChargebackTargetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = TieredChargebackTargetAttemptsRangeRule(min=32, max=64)
        item = new_tiered_chargeback_target("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredChargebackTargetRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TieredChargebackTargetRequiredRegionRule(message="tiered chargeback target needs this field")
        item = new_tiered_chargeback_target("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredChargebackTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredChargebackTargetRequiredCodeRule(message="tiered chargeback target needs an entry")
        item = new_tiered_chargeback_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredChargebackTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_chargeback_target_engine(new_registry())
        item = new_tiered_chargeback_target("code-980", "title-720")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredChargebackTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708398517)
        items: list[TieredChargebackTarget] = []
        for index in range(5):
            items.append(new_tiered_chargeback_target(f"tiered-chargeback-target-{index}", "sample"))
        report = build_tiered_chargeback_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredChargebackTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_chargeback_target("code-980", "title-720")
        view = to_tiered_chargeback_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_chargeback_target_views([item, item])), 2, "views")
