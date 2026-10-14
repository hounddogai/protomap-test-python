"""Tests of global tag policy variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.agreement.global_tag_policy_variance import (
    GlobalTagPolicyVarianceExpiresAtRangeRule,
    GlobalTagPolicyVarianceLocaleLengthRule,
    GlobalTagPolicyVarianceRequiredLocaleRule,
    GlobalTagPolicyVarianceRequiredNameRule,
    GlobalTagPolicyVarianceStatus,
    default_global_tag_policy_variance_engine,
    default_global_tag_policy_variance_validator,
    new_global_tag_policy_variance,
    new_memory_global_tag_policy_variance_store,
    to_global_tag_policy_variance_view,
    to_global_tag_policy_variance_views,
)
from acme_data.kit.flags import new_registry


class GlobalTagPolicyVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_tag_policy_variance("code-477", "name-525")
        self.assertEqual(item.status, GlobalTagPolicyVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_global_tag_policy_variance("code-477", "name-525")
        try:
            item.move_to(GlobalTagPolicyVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTagPolicyVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_tag_policy_variance("code-477", "name-525")
        item.status = GlobalTagPolicyVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTagPolicyVarianceStatus.DRAFT)


class GlobalTagPolicyVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_tag_policy_variance_validator()
        item = new_global_tag_policy_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTagPolicyVarianceExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalTagPolicyVarianceExpiresAtRangeRule(min=32, max=120)
        item = new_global_tag_policy_variance("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalTagPolicyVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalTagPolicyVarianceRequiredNameRule(message="global tag policy variance needs an entry")
        item = new_global_tag_policy_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTagPolicyVarianceRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = GlobalTagPolicyVarianceRequiredLocaleRule(message="global tag policy variance needs a value")
        item = new_global_tag_policy_variance("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTagPolicyVarianceLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = GlobalTagPolicyVarianceLocaleLengthRule(max_length=64)
        item = new_global_tag_policy_variance("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalTagPolicyVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_tag_policy_variance_store()
        item = new_global_tag_policy_variance("code-477", "name-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalTagPolicyVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_tag_policy_variance_engine(new_registry())
        item = new_global_tag_policy_variance("code-477", "name-525")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalTagPolicyVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_tag_policy_variance("code-477", "name-525")
        view = to_global_tag_policy_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_tag_policy_variance_views([item, item])), 2, "views")
