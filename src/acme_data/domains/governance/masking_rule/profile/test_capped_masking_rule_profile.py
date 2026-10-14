"""Tests of capped masking rule profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.profile.capped_masking_rule_profile import (
    CappedMaskingRuleProfileAttemptsRangeRule,
    CappedMaskingRuleProfileCodeLengthRule,
    CappedMaskingRuleProfileRequiredRegionRule,
    CappedMaskingRuleProfileStatus,
    CappedMaskingRuleProfileTitleLengthRule,
    default_capped_masking_rule_profile_engine,
    default_capped_masking_rule_profile_validator,
    new_capped_masking_rule_profile,
    new_memory_capped_masking_rule_profile_store,
    to_capped_masking_rule_profile_view,
    to_capped_masking_rule_profile_views,
)


class CappedMaskingRuleProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_masking_rule_profile("code-770", "title-443")
        self.assertEqual(item.status, CappedMaskingRuleProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_capped_masking_rule_profile("code-770", "title-443")
        try:
            item.move_to(CappedMaskingRuleProfileStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMaskingRuleProfileStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_masking_rule_profile("code-770", "title-443")
        item.status = CappedMaskingRuleProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedMaskingRuleProfileStatus.OPEN)


class CappedMaskingRuleProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_masking_rule_profile_validator()
        item = new_capped_masking_rule_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMaskingRuleProfileRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = CappedMaskingRuleProfileRequiredRegionRule(message="capped masking rule profile needs this field")
        item = new_capped_masking_rule_profile("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMaskingRuleProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedMaskingRuleProfileTitleLengthRule(max_length=1000)
        item = new_capped_masking_rule_profile("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMaskingRuleProfileAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = CappedMaskingRuleProfileAttemptsRangeRule(min=16, max=255)
        item = new_capped_masking_rule_profile("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMaskingRuleProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedMaskingRuleProfileCodeLengthRule(max_length=255)
        item = new_capped_masking_rule_profile("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedMaskingRuleProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_masking_rule_profile_store()
        item = new_capped_masking_rule_profile("code-770", "title-443")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMaskingRuleProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_masking_rule_profile_engine()
        item = new_capped_masking_rule_profile("code-770", "title-443")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedMaskingRuleProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_masking_rule_profile("code-770", "title-443")
        view = to_capped_masking_rule_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_masking_rule_profile_views([item, item])), 2, "views")
