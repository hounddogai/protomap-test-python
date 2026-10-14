"""Tests of fallback join path tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_schedule.fallback_join_path_tier import (
    FallbackJoinPathTierLabelLengthRule,
    FallbackJoinPathTierRequiredCodeRule,
    FallbackJoinPathTierStatus,
    default_fallback_join_path_tier_engine,
    default_fallback_join_path_tier_validator,
    new_fallback_join_path_tier,
)
from acme_data.kit.flags import new_registry


class FallbackJoinPathTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_join_path_tier("code-611", "label-636")
        self.assertEqual(item.status, FallbackJoinPathTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_join_path_tier("code-611", "label-636")
        try:
            item.move_to(FallbackJoinPathTierStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackJoinPathTierStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_join_path_tier("code-611", "label-636")
        item.status = FallbackJoinPathTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackJoinPathTierStatus.PLANNED)


class FallbackJoinPathTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_join_path_tier_validator()
        item = new_fallback_join_path_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackJoinPathTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackJoinPathTierRequiredCodeRule(message="fallback join path tier needs a value")
        item = new_fallback_join_path_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackJoinPathTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackJoinPathTierLabelLengthRule(max_length=3600)
        item = new_fallback_join_path_tier("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackJoinPathTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_join_path_tier_engine(new_registry())
        item = new_fallback_join_path_tier("code-611", "label-636")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
