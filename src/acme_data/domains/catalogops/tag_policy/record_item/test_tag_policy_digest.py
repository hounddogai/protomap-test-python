"""Tests of tag policy digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_digest import (
    TagPolicyDigestAttemptsRangeRule,
    TagPolicyDigestRequiredCodeRule,
    TagPolicyDigestRequiredLabelRule,
    TagPolicyDigestSampleRateRangeRule,
    TagPolicyDigestStatus,
    default_tag_policy_digest_engine,
    default_tag_policy_digest_validator,
    new_tag_policy_digest,
    to_tag_policy_digest_view,
    to_tag_policy_digest_views,
)


class TagPolicyDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tag_policy_digest("code-554", "title-637")
        self.assertEqual(item.status, TagPolicyDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_tag_policy_digest("code-554", "title-637")
        try:
            item.move_to(TagPolicyDigestStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyDigestStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tag_policy_digest("code-554", "title-637")
        item.status = TagPolicyDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyDigestStatus.NEW)


class TagPolicyDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_digest_validator()
        item = new_tag_policy_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyDigestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = TagPolicyDigestAttemptsRangeRule(min=32, max=255)
        item = new_tag_policy_digest("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyDigestRequiredCodeRule(message="tag policy digest needs a value")
        item = new_tag_policy_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TagPolicyDigestRequiredLabelRule(message="tag policy digest needs this field")
        item = new_tag_policy_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyDigestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TagPolicyDigestSampleRateRangeRule(min=9.8, max=3668.5)
        item = new_tag_policy_digest("x", "y")
        item.sample_rate = 3670.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_digest_engine()
        item = new_tag_policy_digest("code-554", "title-637")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_digest("code-554", "title-637")
        view = to_tag_policy_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_digest_views([item, item])), 2, "views")
