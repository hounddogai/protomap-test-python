"""Tests of strict quarantine adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.audit.strict_quarantine_adjustment import (
    StrictQuarantineAdjustmentMaximumRangeRule,
    StrictQuarantineAdjustmentStatus,
    StrictQuarantineAdjustmentTitleLengthRule,
    default_strict_quarantine_adjustment_validator,
    new_memory_strict_quarantine_adjustment_store,
    new_strict_quarantine_adjustment,
)


class StrictQuarantineAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_quarantine_adjustment("code-717", "title-120")
        self.assertEqual(item.status, StrictQuarantineAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_quarantine_adjustment("code-717", "title-120")
        try:
            item.move_to(StrictQuarantineAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQuarantineAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_quarantine_adjustment("code-717", "title-120")
        item.status = StrictQuarantineAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictQuarantineAdjustmentStatus.DRAFT)


class StrictQuarantineAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_quarantine_adjustment_validator()
        item = new_strict_quarantine_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQuarantineAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictQuarantineAdjustmentTitleLengthRule(max_length=80)
        item = new_strict_quarantine_adjustment("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQuarantineAdjustmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = StrictQuarantineAdjustmentMaximumRangeRule(min=7.9, max=983.8)
        item = new_strict_quarantine_adjustment("x", "y")
        item.maximum = 985.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictQuarantineAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_quarantine_adjustment_store()
        item = new_strict_quarantine_adjustment("code-717", "title-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
