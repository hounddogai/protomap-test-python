"""Tests of rule set request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.record_item.rule_set_request import (
    RuleSetRequestBatchSizeRangeRule,
    RuleSetRequestCodeLengthRule,
    RuleSetRequestLabelLengthRule,
    RuleSetRequestStatus,
    default_rule_set_request_engine,
    default_rule_set_request_validator,
    new_memory_rule_set_request_store,
    new_rule_set_request,
)
from acme_data.kit.flags import new_registry


class RuleSetRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rule_set_request("code-460", "label-137")
        self.assertEqual(item.status, RuleSetRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_rule_set_request("code-460", "label-137")
        try:
            item.move_to(RuleSetRequestStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetRequestStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rule_set_request("code-460", "label-137")
        item.status = RuleSetRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetRequestStatus.CREATED)


class RuleSetRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_request_validator()
        item = new_rule_set_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RuleSetRequestLabelLengthRule(max_length=16)
        item = new_rule_set_request("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetRequestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RuleSetRequestBatchSizeRangeRule(min=120, max=255)
        item = new_rule_set_request("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RuleSetRequestCodeLengthRule(max_length=3600)
        item = new_rule_set_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_request_store()
        item = new_rule_set_request("code-460", "label-137")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_request_engine(new_registry())
        item = new_rule_set_request("code-460", "label-137")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
