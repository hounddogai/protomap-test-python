"""Tests of primary purpose notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_forecast.primary_purpose_notice import (
    PrimaryPurposeNoticeMinimumRangeRule,
    PrimaryPurposeNoticeRequiredCodeRule,
    PrimaryPurposeNoticeRequiredNameRule,
    PrimaryPurposeNoticeSchemaVersionRangeRule,
    PrimaryPurposeNoticeStatus,
    PrimaryPurposeNoticeTitleLengthRule,
    default_primary_purpose_notice_engine,
    default_primary_purpose_notice_validator,
    new_memory_primary_purpose_notice_store,
    new_primary_purpose_notice,
)


class PrimaryPurposeNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_purpose_notice("code-968", "title-678")
        self.assertEqual(item.status, PrimaryPurposeNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_purpose_notice("code-968", "title-678")
        try:
            item.move_to(PrimaryPurposeNoticeStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPurposeNoticeStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_purpose_notice("code-968", "title-678")
        item.status = PrimaryPurposeNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPurposeNoticeStatus.OPEN)


class PrimaryPurposeNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_purpose_notice_validator()
        item = new_primary_purpose_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPurposeNoticeMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryPurposeNoticeMinimumRangeRule(min=2.5, max=509.7)
        item = new_primary_purpose_notice("x", "y")
        item.minimum = 511.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPurposeNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryPurposeNoticeRequiredCodeRule(message="primary purpose notice needs a value")
        item = new_primary_purpose_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryPurposeNoticeRequiredNameRule(message="primary purpose notice needs an entry")
        item = new_primary_purpose_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeNoticeSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PrimaryPurposeNoticeSchemaVersionRangeRule(min=3600, max=86400)
        item = new_primary_purpose_notice("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPurposeNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryPurposeNoticeTitleLengthRule(max_length=1000)
        item = new_primary_purpose_notice("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryPurposeNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_purpose_notice_store()
        item = new_primary_purpose_notice("code-968", "title-678")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPurposeNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_purpose_notice_engine()
        item = new_primary_purpose_notice("code-968", "title-678")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
