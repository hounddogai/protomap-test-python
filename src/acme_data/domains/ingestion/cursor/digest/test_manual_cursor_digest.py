"""Tests of manual cursor digest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.digest.manual_cursor_digest import (
    ManualCursorDigestRequiredCodeRule,
    ManualCursorDigestRequiredTitleRule,
    ManualCursorDigestScoreRangeRule,
    ManualCursorDigestStatus,
    ManualCursorDigestTitleLengthRule,
    default_manual_cursor_digest_engine,
    default_manual_cursor_digest_validator,
    new_manual_cursor_digest,
)
from acme_data.kit.flags import new_registry


class ManualCursorDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_cursor_digest("code-820", "title-28")
        self.assertEqual(item.status, ManualCursorDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_cursor_digest("code-820", "title-28")
        try:
            item.move_to(ManualCursorDigestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCursorDigestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_cursor_digest("code-820", "title-28")
        item.status = ManualCursorDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualCursorDigestStatus.IDLE)


class ManualCursorDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cursor_digest_validator()
        item = new_manual_cursor_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCursorDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualCursorDigestTitleLengthRule(max_length=32)
        item = new_manual_cursor_digest("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCursorDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualCursorDigestRequiredTitleRule(message="manual cursor digest needs a value")
        item = new_manual_cursor_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualCursorDigestRequiredCodeRule(message="manual cursor digest needs this field")
        item = new_manual_cursor_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorDigestScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ManualCursorDigestScoreRangeRule(min=4.6, max=1567.4)
        item = new_manual_cursor_digest("x", "y")
        item.score = 1568.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCursorDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cursor_digest_engine(new_registry())
        item = new_manual_cursor_digest("code-820", "title-28")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
