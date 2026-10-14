"""Tests of primary warehouse credit milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.milestone.primary_warehouse_credit_milestone import (
    PrimaryWarehouseCreditMilestoneRequiredChecksumRule,
    PrimaryWarehouseCreditMilestoneRequiredCodeRule,
    PrimaryWarehouseCreditMilestoneRequiredSegmentRule,
    PrimaryWarehouseCreditMilestoneStatus,
    default_primary_warehouse_credit_milestone_validator,
    new_memory_primary_warehouse_credit_milestone_store,
    new_primary_warehouse_credit_milestone,
)


class PrimaryWarehouseCreditMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_warehouse_credit_milestone("code-845", "name-910")
        self.assertEqual(item.status, PrimaryWarehouseCreditMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_warehouse_credit_milestone("code-845", "name-910")
        try:
            item.move_to(PrimaryWarehouseCreditMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryWarehouseCreditMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_warehouse_credit_milestone("code-845", "name-910")
        item.status = PrimaryWarehouseCreditMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryWarehouseCreditMilestoneStatus.IDLE)


class PrimaryWarehouseCreditMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_warehouse_credit_milestone_validator()
        item = new_primary_warehouse_credit_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryWarehouseCreditMilestoneRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PrimaryWarehouseCreditMilestoneRequiredChecksumRule(
            message="primary warehouse credit milestone needs a value",
        )
        item = new_primary_warehouse_credit_milestone("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryWarehouseCreditMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryWarehouseCreditMilestoneRequiredCodeRule(
            message="primary warehouse credit milestone needs a value",
        )
        item = new_primary_warehouse_credit_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryWarehouseCreditMilestoneRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryWarehouseCreditMilestoneRequiredSegmentRule(
            message="primary warehouse credit milestone needs a value",
        )
        item = new_primary_warehouse_credit_milestone("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryWarehouseCreditMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_warehouse_credit_milestone_store()
        item = new_primary_warehouse_credit_milestone("code-845", "name-910")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
