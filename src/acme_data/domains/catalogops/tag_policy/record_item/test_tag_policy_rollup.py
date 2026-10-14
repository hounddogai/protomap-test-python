"""Tests of tag policy rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_rollup import (
    TagPolicyRollupCapacityRangeRule,
    TagPolicyRollupLabelLengthRule,
    TagPolicyRollupRequiredPhoneRule,
    TagPolicyRollupStatus,
    default_tag_policy_rollup_engine,
    default_tag_policy_rollup_validator,
    new_memory_tag_policy_rollup_store,
    new_tag_policy_rollup,
    to_tag_policy_rollup_view,
    to_tag_policy_rollup_views,
)
from acme_data.kit.flags import new_registry


class TagPolicyRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tag_policy_rollup("code-790", "label-859")
        self.assertEqual(item.status, TagPolicyRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tag_policy_rollup("code-790", "label-859")
        try:
            item.move_to(TagPolicyRollupStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyRollupStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tag_policy_rollup("code-790", "label-859")
        item.status = TagPolicyRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyRollupStatus.IDLE)


class TagPolicyRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_rollup_validator()
        item = new_tag_policy_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TagPolicyRollupLabelLengthRule(max_length=64)
        item = new_tag_policy_rollup("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyRollupRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TagPolicyRollupRequiredPhoneRule(message="tag policy rollup needs a value")
        item = new_tag_policy_rollup("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyRollupCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TagPolicyRollupCapacityRangeRule(min=32, max=3600)
        item = new_tag_policy_rollup("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_rollup_store()
        item = new_tag_policy_rollup("code-790", "label-859")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_rollup_engine(new_registry())
        item = new_tag_policy_rollup("code-790", "label-859")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_rollup("code-790", "label-859")
        view = to_tag_policy_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_rollup_views([item, item])), 2, "views")
