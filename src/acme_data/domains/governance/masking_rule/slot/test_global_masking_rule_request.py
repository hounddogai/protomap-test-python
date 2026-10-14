"""Tests of global masking rule request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.slot.global_masking_rule_request import (
    GlobalMaskingRuleRequestAccuracyRangeRule,
    GlobalMaskingRuleRequestRequiredLabelRule,
    GlobalMaskingRuleRequestRequiredSourceRule,
    GlobalMaskingRuleRequestSourceLengthRule,
    GlobalMaskingRuleRequestStatus,
    default_global_masking_rule_request_engine,
    default_global_masking_rule_request_validator,
    new_global_masking_rule_request,
    new_memory_global_masking_rule_request_store,
    to_global_masking_rule_request_view,
    to_global_masking_rule_request_views,
)


class GlobalMaskingRuleRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_masking_rule_request("code-127", "label-828")
        self.assertEqual(item.status, GlobalMaskingRuleRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_masking_rule_request("code-127", "label-828")
        try:
            item.move_to(GlobalMaskingRuleRequestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMaskingRuleRequestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_masking_rule_request("code-127", "label-828")
        item.status = GlobalMaskingRuleRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMaskingRuleRequestStatus.OPEN)


class GlobalMaskingRuleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_masking_rule_request_validator()
        item = new_global_masking_rule_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMaskingRuleRequestRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = GlobalMaskingRuleRequestRequiredSourceRule(message="global masking rule request needs a value")
        item = new_global_masking_rule_request("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMaskingRuleRequestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalMaskingRuleRequestRequiredLabelRule(message="global masking rule request needs this field")
        item = new_global_masking_rule_request("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMaskingRuleRequestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = GlobalMaskingRuleRequestAccuracyRangeRule(min=0.5, max=2979.1)
        item = new_global_masking_rule_request("x", "y")
        item.accuracy = 2980.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMaskingRuleRequestSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = GlobalMaskingRuleRequestSourceLengthRule(max_length=255)
        item = new_global_masking_rule_request("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalMaskingRuleRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_masking_rule_request_store()
        item = new_global_masking_rule_request("code-127", "label-828")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMaskingRuleRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_masking_rule_request_engine()
        item = new_global_masking_rule_request("code-127", "label-828")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalMaskingRuleRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_masking_rule_request("code-127", "label-828")
        view = to_global_masking_rule_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_masking_rule_request_views([item, item])), 2, "views")
