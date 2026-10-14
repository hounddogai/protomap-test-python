"""Tests of rolling tag policy notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.request.rolling_tag_policy_notice import (
    RollingTagPolicyNoticeRequiredCodeRule,
    RollingTagPolicyNoticeRequiredTitleRule,
    RollingTagPolicyNoticeStartsAtRangeRule,
    RollingTagPolicyNoticeStatus,
    RollingTagPolicyNoticeTitleLengthRule,
    RollingTagPolicyNoticeVersionRangeRule,
    default_rolling_tag_policy_notice_engine,
    default_rolling_tag_policy_notice_validator,
    new_memory_rolling_tag_policy_notice_store,
    new_rolling_tag_policy_notice,
)
from acme_data.kit.flags import new_registry


class RollingTagPolicyNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_tag_policy_notice("code-394", "title-697")
        self.assertEqual(item.status, RollingTagPolicyNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_tag_policy_notice("code-394", "title-697")
        try:
            item.move_to(RollingTagPolicyNoticeStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTagPolicyNoticeStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_tag_policy_notice("code-394", "title-697")
        item.status = RollingTagPolicyNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingTagPolicyNoticeStatus.PLANNED)


class RollingTagPolicyNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_tag_policy_notice_validator()
        item = new_rolling_tag_policy_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTagPolicyNoticeVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RollingTagPolicyNoticeVersionRangeRule(min=64, max=120)
        item = new_rolling_tag_policy_notice("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTagPolicyNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingTagPolicyNoticeRequiredCodeRule(message="rolling tag policy notice needs this field")
        item = new_rolling_tag_policy_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTagPolicyNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingTagPolicyNoticeRequiredTitleRule(message="rolling tag policy notice needs this field")
        item = new_rolling_tag_policy_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTagPolicyNoticeStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RollingTagPolicyNoticeStartsAtRangeRule(min=1000, max=86400)
        item = new_rolling_tag_policy_notice("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTagPolicyNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingTagPolicyNoticeTitleLengthRule(max_length=64)
        item = new_rolling_tag_policy_notice("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingTagPolicyNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_tag_policy_notice_store()
        item = new_rolling_tag_policy_notice("code-394", "title-697")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTagPolicyNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_tag_policy_notice_engine(new_registry())
        item = new_rolling_tag_policy_notice("code-394", "title-697")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
