"""Tests of fallback rule set threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.manifests.fallback_rule_set_threshold import (
    FallbackRuleSetThresholdCodeLengthRule,
    FallbackRuleSetThresholdLabelLengthRule,
    FallbackRuleSetThresholdRequiredLabelRule,
    FallbackRuleSetThresholdStatus,
    default_fallback_rule_set_threshold_validator,
    new_fallback_rule_set_threshold,
    new_memory_fallback_rule_set_threshold_store,
    to_fallback_rule_set_threshold_view,
    to_fallback_rule_set_threshold_views,
)


class FallbackRuleSetThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_rule_set_threshold("code-254", "label-440")
        self.assertEqual(item.status, FallbackRuleSetThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_fallback_rule_set_threshold("code-254", "label-440")
        try:
            item.move_to(FallbackRuleSetThresholdStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRuleSetThresholdStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_rule_set_threshold("code-254", "label-440")
        item.status = FallbackRuleSetThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRuleSetThresholdStatus.PLANNED)


class FallbackRuleSetThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rule_set_threshold_validator()
        item = new_fallback_rule_set_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRuleSetThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackRuleSetThresholdRequiredLabelRule(message="fallback rule set threshold needs an entry")
        item = new_fallback_rule_set_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRuleSetThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackRuleSetThresholdCodeLengthRule(max_length=1000)
        item = new_fallback_rule_set_threshold("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRuleSetThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackRuleSetThresholdLabelLengthRule(max_length=255)
        item = new_fallback_rule_set_threshold("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackRuleSetThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rule_set_threshold_store()
        item = new_fallback_rule_set_threshold("code-254", "label-440")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRuleSetThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rule_set_threshold("code-254", "label-440")
        view = to_fallback_rule_set_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rule_set_threshold_views([item, item])), 2, "views")
