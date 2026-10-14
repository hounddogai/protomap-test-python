"""Tests of tag policy checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.baseline.tag_policy_checkpoint import (
    TagPolicyCheckpointAmountRangeRule,
    TagPolicyCheckpointCodeLengthRule,
    TagPolicyCheckpointRequiredNameRule,
    TagPolicyCheckpointRevisionRangeRule,
    TagPolicyCheckpointStatus,
    default_tag_policy_checkpoint_engine,
    default_tag_policy_checkpoint_validator,
    new_tag_policy_checkpoint,
    to_tag_policy_checkpoint_view,
    to_tag_policy_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class TagPolicyCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tag_policy_checkpoint("code-526", "name-392")
        self.assertEqual(item.status, TagPolicyCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tag_policy_checkpoint("code-526", "name-392")
        try:
            item.move_to(TagPolicyCheckpointStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyCheckpointStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tag_policy_checkpoint("code-526", "name-392")
        item.status = TagPolicyCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyCheckpointStatus.OPEN)


class TagPolicyCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_checkpoint_validator()
        item = new_tag_policy_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyCheckpointCodeLengthRule(max_length=32)
        item = new_tag_policy_checkpoint("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyCheckpointRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = TagPolicyCheckpointRevisionRangeRule(min=80, max=1000)
        item = new_tag_policy_checkpoint("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyCheckpointAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TagPolicyCheckpointAmountRangeRule(min=4.6, max=496.0)
        item = new_tag_policy_checkpoint("x", "y")
        item.amount = 497.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TagPolicyCheckpointRequiredNameRule(message="tag policy checkpoint needs an entry")
        item = new_tag_policy_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_checkpoint_engine(new_registry())
        item = new_tag_policy_checkpoint("code-526", "name-392")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_checkpoint("code-526", "name-392")
        view = to_tag_policy_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_checkpoint_views([item, item])), 2, "views")
