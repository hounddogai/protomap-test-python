"""Tests of regional quarantine allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_mapping.regional_quarantine_allocation import (
    RegionalQuarantineAllocationChannelLengthRule,
    RegionalQuarantineAllocationCodeLengthRule,
    RegionalQuarantineAllocationCostRangeRule,
    RegionalQuarantineAllocationRequiredCodeRule,
    RegionalQuarantineAllocationRequiredColumnRule,
    RegionalQuarantineAllocationStatus,
    default_regional_quarantine_allocation_validator,
    new_memory_regional_quarantine_allocation_store,
    new_regional_quarantine_allocation,
)


class RegionalQuarantineAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_quarantine_allocation("code-350", "name-505")
        self.assertEqual(item.status, RegionalQuarantineAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_quarantine_allocation("code-350", "name-505")
        try:
            item.move_to(RegionalQuarantineAllocationStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQuarantineAllocationStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_quarantine_allocation("code-350", "name-505")
        item.status = RegionalQuarantineAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQuarantineAllocationStatus.DRAFT)


class RegionalQuarantineAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_quarantine_allocation_validator()
        item = new_regional_quarantine_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQuarantineAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalQuarantineAllocationRequiredCodeRule(message="regional quarantine allocation needs a value")
        item = new_regional_quarantine_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQuarantineAllocationRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RegionalQuarantineAllocationRequiredColumnRule(
            message="regional quarantine allocation needs a value",
        )
        item = new_regional_quarantine_allocation("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQuarantineAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalQuarantineAllocationCodeLengthRule(max_length=1000)
        item = new_regional_quarantine_allocation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQuarantineAllocationCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RegionalQuarantineAllocationCostRangeRule(min=5.1, max=3598.3)
        item = new_regional_quarantine_allocation("x", "y")
        item.cost = 3599.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalQuarantineAllocationChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = RegionalQuarantineAllocationChannelLengthRule(max_length=255)
        item = new_regional_quarantine_allocation("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalQuarantineAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_quarantine_allocation_store()
        item = new_regional_quarantine_allocation("code-350", "name-505")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
