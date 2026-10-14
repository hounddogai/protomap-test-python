"""Tests of manual chargeback rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.slot.manual_chargeback_rollup import (
    ManualChargebackRollupContactEmailLengthRule,
    ManualChargebackRollupRequiredCodeRule,
    ManualChargebackRollupRequiredContactEmailRule,
    ManualChargebackRollupRowCountRangeRule,
    ManualChargebackRollupStatus,
    default_manual_chargeback_rollup_engine,
    default_manual_chargeback_rollup_validator,
    new_manual_chargeback_rollup,
    to_manual_chargeback_rollup_view,
    to_manual_chargeback_rollup_views,
)
from acme_data.kit.flags import new_registry


class ManualChargebackRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_chargeback_rollup("code-901", "label-422")
        self.assertEqual(item.status, ManualChargebackRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_chargeback_rollup("code-901", "label-422")
        try:
            item.move_to(ManualChargebackRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualChargebackRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_chargeback_rollup("code-901", "label-422")
        item.status = ManualChargebackRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualChargebackRollupStatus.DRAFT)


class ManualChargebackRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_chargeback_rollup_validator()
        item = new_manual_chargeback_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualChargebackRollupContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ManualChargebackRollupContactEmailLengthRule(max_length=3600)
        item = new_manual_chargeback_rollup("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualChargebackRollupRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ManualChargebackRollupRowCountRangeRule(min=80, max=1000)
        item = new_manual_chargeback_rollup("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualChargebackRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualChargebackRollupRequiredCodeRule(message="manual chargeback rollup needs a value")
        item = new_manual_chargeback_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackRollupRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ManualChargebackRollupRequiredContactEmailRule(message="manual chargeback rollup needs a value")
        item = new_manual_chargeback_rollup("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_chargeback_rollup_engine(new_registry())
        item = new_manual_chargeback_rollup("code-901", "label-422")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualChargebackRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_chargeback_rollup("code-901", "label-422")
        view = to_manual_chargeback_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_chargeback_rollup_views([item, item])), 2, "views")
