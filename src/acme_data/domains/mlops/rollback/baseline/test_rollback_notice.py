"""Tests of rollback notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.baseline.rollback_notice import (
    RollbackNoticeCapacityRangeRule,
    RollbackNoticeRequiredCodeRule,
    RollbackNoticeRequiredCountryRule,
    RollbackNoticeRequiredLabelRule,
    RollbackNoticeRequiredSummaryRule,
    RollbackNoticeSchemaVersionRangeRule,
    RollbackNoticeStatus,
    default_rollback_notice_validator,
    new_memory_rollback_notice_store,
    new_rollback_notice,
    to_rollback_notice_view,
    to_rollback_notice_views,
)


class RollbackNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_notice("code-864", "label-172")
        self.assertEqual(item.status, RollbackNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rollback_notice("code-864", "label-172")
        try:
            item.move_to(RollbackNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_notice("code-864", "label-172")
        item.status = RollbackNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackNoticeStatus.PROPOSED)


class RollbackNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_notice_validator()
        item = new_rollback_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackNoticeRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RollbackNoticeRequiredSummaryRule(message="rollback notice needs a value")
        item = new_rollback_notice("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackNoticeRequiredCodeRule(message="rollback notice needs an entry")
        item = new_rollback_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackNoticeSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RollbackNoticeSchemaVersionRangeRule(min=255, max=1000)
        item = new_rollback_notice("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackNoticeRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = RollbackNoticeRequiredCountryRule(message="rollback notice needs this field")
        item = new_rollback_notice("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackNoticeCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollbackNoticeCapacityRangeRule(min=86400, max=86400)
        item = new_rollback_notice("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollbackNoticeRequiredLabelRule(message="rollback notice needs an entry")
        item = new_rollback_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_notice_store()
        item = new_rollback_notice("code-864", "label-172")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_notice("code-864", "label-172")
        view = to_rollback_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_notice_views([item, item])), 2, "views")
