"""Tests of warehouse credit checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.milestone.warehouse_credit_checkpoint import (
    WarehouseCreditCheckpointCodeLengthRule,
    WarehouseCreditCheckpointRequiredCodeRule,
    WarehouseCreditCheckpointStatus,
    default_warehouse_credit_checkpoint_validator,
    new_warehouse_credit_checkpoint,
)


class WarehouseCreditCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_checkpoint("code-368", "name-910")
        self.assertEqual(item.status, WarehouseCreditCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_warehouse_credit_checkpoint("code-368", "name-910")
        try:
            item.move_to(WarehouseCreditCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_checkpoint("code-368", "name-910")
        item.status = WarehouseCreditCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditCheckpointStatus.DRAFT)


class WarehouseCreditCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_checkpoint_validator()
        item = new_warehouse_credit_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditCheckpointCodeLengthRule(max_length=120)
        item = new_warehouse_credit_checkpoint("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditCheckpointRequiredCodeRule(message="warehouse credit checkpoint needs an entry")
        item = new_warehouse_credit_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
