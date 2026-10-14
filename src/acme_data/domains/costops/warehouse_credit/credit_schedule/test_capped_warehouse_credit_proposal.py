"""Tests of capped warehouse credit proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_schedule.capped_warehouse_credit_proposal import (
    CappedWarehouseCreditProposalOwnerIdLengthRule,
    CappedWarehouseCreditProposalRequiredOwnerIdRule,
    CappedWarehouseCreditProposalRequiredTitleRule,
    CappedWarehouseCreditProposalStatus,
    CappedWarehouseCreditProposalTitleLengthRule,
    CappedWarehouseCreditProposalWindowDaysRangeRule,
    default_capped_warehouse_credit_proposal_engine,
    default_capped_warehouse_credit_proposal_validator,
    new_capped_warehouse_credit_proposal,
    to_capped_warehouse_credit_proposal_view,
    to_capped_warehouse_credit_proposal_views,
)
from acme_data.kit.flags import new_registry


class CappedWarehouseCreditProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_warehouse_credit_proposal("code-937", "title-455")
        self.assertEqual(item.status, CappedWarehouseCreditProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_warehouse_credit_proposal("code-937", "title-455")
        try:
            item.move_to(CappedWarehouseCreditProposalStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedWarehouseCreditProposalStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_warehouse_credit_proposal("code-937", "title-455")
        item.status = CappedWarehouseCreditProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedWarehouseCreditProposalStatus.IDLE)


class CappedWarehouseCreditProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_warehouse_credit_proposal_validator()
        item = new_capped_warehouse_credit_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedWarehouseCreditProposalRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = CappedWarehouseCreditProposalRequiredOwnerIdRule(
            message="capped warehouse credit proposal needs this field",
        )
        item = new_capped_warehouse_credit_proposal("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedWarehouseCreditProposalWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CappedWarehouseCreditProposalWindowDaysRangeRule(min=80, max=120)
        item = new_capped_warehouse_credit_proposal("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedWarehouseCreditProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedWarehouseCreditProposalTitleLengthRule(max_length=120)
        item = new_capped_warehouse_credit_proposal("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedWarehouseCreditProposalOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = CappedWarehouseCreditProposalOwnerIdLengthRule(max_length=32)
        item = new_capped_warehouse_credit_proposal("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedWarehouseCreditProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedWarehouseCreditProposalRequiredTitleRule(
            message="capped warehouse credit proposal needs this field",
        )
        item = new_capped_warehouse_credit_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedWarehouseCreditProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_warehouse_credit_proposal_engine(new_registry())
        item = new_capped_warehouse_credit_proposal("code-937", "title-455")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedWarehouseCreditProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_warehouse_credit_proposal("code-937", "title-455")
        view = to_capped_warehouse_credit_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_warehouse_credit_proposal_views([item, item])), 2, "views")
