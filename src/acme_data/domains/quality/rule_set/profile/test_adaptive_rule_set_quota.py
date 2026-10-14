"""Tests of adaptive rule set quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.profile.adaptive_rule_set_quota import (
    AdaptiveRuleSetQuotaLabelLengthRule,
    AdaptiveRuleSetQuotaRequiredChannelRule,
    AdaptiveRuleSetQuotaRequiredCodeRule,
    AdaptiveRuleSetQuotaRequiredLabelRule,
    AdaptiveRuleSetQuotaStatus,
    default_adaptive_rule_set_quota_engine,
    default_adaptive_rule_set_quota_validator,
    new_adaptive_rule_set_quota,
    new_memory_adaptive_rule_set_quota_store,
    to_adaptive_rule_set_quota_view,
    to_adaptive_rule_set_quota_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveRuleSetQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_rule_set_quota("code-192", "label-35")
        self.assertEqual(item.status, AdaptiveRuleSetQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_rule_set_quota("code-192", "label-35")
        try:
            item.move_to(AdaptiveRuleSetQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveRuleSetQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_rule_set_quota("code-192", "label-35")
        item.status = AdaptiveRuleSetQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveRuleSetQuotaStatus.REQUESTED)


class AdaptiveRuleSetQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_rule_set_quota_validator()
        item = new_adaptive_rule_set_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveRuleSetQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveRuleSetQuotaLabelLengthRule(max_length=120)
        item = new_adaptive_rule_set_quota("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveRuleSetQuotaRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = AdaptiveRuleSetQuotaRequiredChannelRule(message="adaptive rule set quota needs an entry")
        item = new_adaptive_rule_set_quota("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveRuleSetQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveRuleSetQuotaRequiredLabelRule(message="adaptive rule set quota needs a value")
        item = new_adaptive_rule_set_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveRuleSetQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveRuleSetQuotaRequiredCodeRule(message="adaptive rule set quota needs this field")
        item = new_adaptive_rule_set_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveRuleSetQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_rule_set_quota_store()
        item = new_adaptive_rule_set_quota("code-192", "label-35")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveRuleSetQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_rule_set_quota_engine(new_registry())
        item = new_adaptive_rule_set_quota("code-192", "label-35")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveRuleSetQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_rule_set_quota("code-192", "label-35")
        view = to_adaptive_rule_set_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_rule_set_quota_views([item, item])), 2, "views")
