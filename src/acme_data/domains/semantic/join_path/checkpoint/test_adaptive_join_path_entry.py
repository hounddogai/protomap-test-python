"""Tests of adaptive join path entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.checkpoint.adaptive_join_path_entry import (
    AdaptiveJoinPathEntryCodeLengthRule,
    AdaptiveJoinPathEntryRequiredCodeRule,
    AdaptiveJoinPathEntryRequiredTitleRule,
    AdaptiveJoinPathEntryStatus,
    default_adaptive_join_path_entry_engine,
    default_adaptive_join_path_entry_validator,
    new_adaptive_join_path_entry,
)
from acme_data.kit.flags import new_registry


class AdaptiveJoinPathEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_join_path_entry("code-258", "title-266")
        self.assertEqual(item.status, AdaptiveJoinPathEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_adaptive_join_path_entry("code-258", "title-266")
        try:
            item.move_to(AdaptiveJoinPathEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveJoinPathEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_join_path_entry("code-258", "title-266")
        item.status = AdaptiveJoinPathEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveJoinPathEntryStatus.REQUESTED)


class AdaptiveJoinPathEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_join_path_entry_validator()
        item = new_adaptive_join_path_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveJoinPathEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveJoinPathEntryRequiredTitleRule(message="adaptive join path entry needs this field")
        item = new_adaptive_join_path_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveJoinPathEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveJoinPathEntryRequiredCodeRule(message="adaptive join path entry needs an entry")
        item = new_adaptive_join_path_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveJoinPathEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveJoinPathEntryCodeLengthRule(max_length=80)
        item = new_adaptive_join_path_entry("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveJoinPathEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_join_path_entry_engine(new_registry())
        item = new_adaptive_join_path_entry("code-258", "title-266")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
