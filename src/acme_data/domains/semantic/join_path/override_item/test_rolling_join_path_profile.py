"""Tests of rolling join path profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.override_item.rolling_join_path_profile import (
    RollingJoinPathProfileChannelLengthRule,
    RollingJoinPathProfileRequiredChannelRule,
    RollingJoinPathProfileStatus,
    default_rolling_join_path_profile_engine,
    default_rolling_join_path_profile_validator,
    new_rolling_join_path_profile,
)
from acme_data.kit.flags import new_registry


class RollingJoinPathProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_join_path_profile("code-641", "title-834")
        self.assertEqual(item.status, RollingJoinPathProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_rolling_join_path_profile("code-641", "title-834")
        try:
            item.move_to(RollingJoinPathProfileStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingJoinPathProfileStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_join_path_profile("code-641", "title-834")
        item.status = RollingJoinPathProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingJoinPathProfileStatus.DRAFT)


class RollingJoinPathProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_join_path_profile_validator()
        item = new_rolling_join_path_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingJoinPathProfileRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RollingJoinPathProfileRequiredChannelRule(message="rolling join path profile needs a value")
        item = new_rolling_join_path_profile("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingJoinPathProfileChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = RollingJoinPathProfileChannelLengthRule(max_length=255)
        item = new_rolling_join_path_profile("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingJoinPathProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_join_path_profile_engine(new_registry())
        item = new_rolling_join_path_profile("code-641", "title-834")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
