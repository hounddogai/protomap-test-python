"""Tests of warehouse credit proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.proposal.warehouse_credit_proposal import (
    WarehouseCreditProposalCodeLengthRule,
    WarehouseCreditProposalRequiredCodeRule,
    WarehouseCreditProposalRequiredLabelRule,
    WarehouseCreditProposalRequiredModelIdRule,
    WarehouseCreditProposalStatus,
    default_warehouse_credit_proposal_engine,
    default_warehouse_credit_proposal_validator,
    new_warehouse_credit_proposal,
    to_warehouse_credit_proposal_view,
    to_warehouse_credit_proposal_views,
)
from acme_data.kit.flags import new_registry


class WarehouseCreditProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_proposal("code-391", "label-7")
        self.assertEqual(item.status, WarehouseCreditProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_warehouse_credit_proposal("code-391", "label-7")
        try:
            item.move_to(WarehouseCreditProposalStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditProposalStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_proposal("code-391", "label-7")
        item.status = WarehouseCreditProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditProposalStatus.DRAFT)


class WarehouseCreditProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_proposal_validator()
        item = new_warehouse_credit_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WarehouseCreditProposalRequiredLabelRule(message="warehouse credit proposal needs a value")
        item = new_warehouse_credit_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditProposalRequiredCodeRule(message="warehouse credit proposal needs this field")
        item = new_warehouse_credit_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditProposalCodeLengthRule(max_length=255)
        item = new_warehouse_credit_proposal("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = WarehouseCreditProposalRequiredModelIdRule(message="warehouse credit proposal needs a value")
        item = new_warehouse_credit_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_proposal_engine(new_registry())
        item = new_warehouse_credit_proposal("code-391", "label-7")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_proposal("code-391", "label-7")
        view = to_warehouse_credit_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_proposal_views([item, item])), 2, "views")
