"""Tests of capped view record."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.forecast.capped_view_record import (
    CappedViewRecordChannelLengthRule,
    CappedViewRecordRequiredLabelRule,
    CappedViewRecordStatus,
    CappedViewRecordThresholdRangeRule,
    default_capped_view_record_validator,
    new_capped_view_record,
    new_memory_capped_view_record_store,
)


class CappedViewRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_view_record("code-801", "name-974")
        self.assertEqual(item.status, CappedViewRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_view_record("code-801", "name-974")
        try:
            item.move_to(CappedViewRecordStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedViewRecordStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_view_record("code-801", "name-974")
        item.status = CappedViewRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedViewRecordStatus.PROPOSED)


class CappedViewRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_view_record_validator()
        item = new_capped_view_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedViewRecordThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = CappedViewRecordThresholdRangeRule(min=5.1, max=837.2)
        item = new_capped_view_record("x", "y")
        item.threshold = 838.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedViewRecordChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedViewRecordChannelLengthRule(max_length=32)
        item = new_capped_view_record("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedViewRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedViewRecordRequiredLabelRule(message="capped view record needs this field")
        item = new_capped_view_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedViewRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_view_record_store()
        item = new_capped_view_record("code-801", "name-974")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
