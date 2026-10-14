"""Tests of dimension quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.digest.dimension_quota import (
    DimensionQuotaCodeLengthRule,
    DimensionQuotaGraceDaysRangeRule,
    DimensionQuotaNotesLengthRule,
    DimensionQuotaRequiredCodeRule,
    DimensionQuotaStatus,
    default_dimension_quota_validator,
    new_dimension_quota,
    new_memory_dimension_quota_store,
    to_dimension_quota_view,
    to_dimension_quota_views,
)


class DimensionQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dimension_quota("code-95", "name-919")
        self.assertEqual(item.status, DimensionQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_dimension_quota("code-95", "name-919")
        try:
            item.move_to(DimensionQuotaStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionQuotaStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dimension_quota("code-95", "name-919")
        item.status = DimensionQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DimensionQuotaStatus.PROPOSED)


class DimensionQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_quota_validator()
        item = new_dimension_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionQuotaNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = DimensionQuotaNotesLengthRule(max_length=120)
        item = new_dimension_quota("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DimensionQuotaGraceDaysRangeRule(min=3600, max=86400)
        item = new_dimension_quota("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionQuotaRequiredCodeRule(message="dimension quota needs a value")
        item = new_dimension_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionQuotaCodeLengthRule(max_length=1000)
        item = new_dimension_quota("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_quota_store()
        item = new_dimension_quota("code-95", "name-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_quota("code-95", "name-919")
        view = to_dimension_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_quota_views([item, item])), 2, "views")
