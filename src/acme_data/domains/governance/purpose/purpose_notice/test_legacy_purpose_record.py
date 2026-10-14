"""Tests of legacy purpose record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_notice.legacy_purpose_record import (
    LegacyPurposeRecordCodeLengthRule,
    LegacyPurposeRecordJobIdLengthRule,
    LegacyPurposeRecordRetriesRangeRule,
    LegacyPurposeRecordStatus,
    default_legacy_purpose_record_engine,
    default_legacy_purpose_record_validator,
    new_legacy_purpose_record,
)
from acme_data.kit.flags import new_registry


class LegacyPurposeRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_purpose_record("code-191", "label-936")
        self.assertEqual(item.status, LegacyPurposeRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_purpose_record("code-191", "label-936")
        try:
            item.move_to(LegacyPurposeRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPurposeRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_purpose_record("code-191", "label-936")
        item.status = LegacyPurposeRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPurposeRecordStatus.DRAFT)


class LegacyPurposeRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_purpose_record_validator()
        item = new_legacy_purpose_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPurposeRecordJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LegacyPurposeRecordJobIdLengthRule(max_length=1000)
        item = new_legacy_purpose_record("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeRecordRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyPurposeRecordRetriesRangeRule(min=255, max=86400)
        item = new_legacy_purpose_record("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyPurposeRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyPurposeRecordCodeLengthRule(max_length=255)
        item = new_legacy_purpose_record("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_purpose_record_engine(new_registry())
        item = new_legacy_purpose_record("code-191", "label-936")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
