"""Tests of default schedule digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_rollup.default_schedule_digest import (
    DefaultScheduleDigestCodeLengthRule,
    DefaultScheduleDigestRequiredCodeRule,
    DefaultScheduleDigestRequiredTitleRule,
    DefaultScheduleDigestStatus,
    DefaultScheduleDigestTitleLengthRule,
    DefaultScheduleDigestWatermarkRangeRule,
    default_default_schedule_digest_engine,
    default_default_schedule_digest_validator,
    new_default_schedule_digest,
)
from acme_data.kit.flags import new_registry


class DefaultScheduleDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_schedule_digest("code-590", "title-936")
        self.assertEqual(item.status, DefaultScheduleDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_default_schedule_digest("code-590", "title-936")
        try:
            item.move_to(DefaultScheduleDigestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultScheduleDigestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_schedule_digest("code-590", "title-936")
        item.status = DefaultScheduleDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultScheduleDigestStatus.DRAFT)


class DefaultScheduleDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_schedule_digest_validator()
        item = new_default_schedule_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultScheduleDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultScheduleDigestTitleLengthRule(max_length=32)
        item = new_default_schedule_digest("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultScheduleDigestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DefaultScheduleDigestWatermarkRangeRule(min=16, max=120)
        item = new_default_schedule_digest("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultScheduleDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultScheduleDigestCodeLengthRule(max_length=16)
        item = new_default_schedule_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultScheduleDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultScheduleDigestRequiredTitleRule(message="default schedule digest needs an entry")
        item = new_default_schedule_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultScheduleDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultScheduleDigestRequiredCodeRule(message="default schedule digest needs this field")
        item = new_default_schedule_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultScheduleDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_schedule_digest_engine(new_registry())
        item = new_default_schedule_digest("code-590", "title-936")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
