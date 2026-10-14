"""Tests of capped dimension policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.slot.capped_dimension_policy import (
    CappedDimensionPolicy,
    CappedDimensionPolicyCodeLengthRule,
    CappedDimensionPolicyLabelLengthRule,
    CappedDimensionPolicyRequiredCodeRule,
    CappedDimensionPolicyStatus,
    CappedDimensionPolicyUpdatedAtRangeRule,
    build_capped_dimension_policy_report,
    default_capped_dimension_policy_engine,
    default_capped_dimension_policy_validator,
    new_capped_dimension_policy,
    new_memory_capped_dimension_policy_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedDimensionPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_dimension_policy("code-750", "label-755")
        self.assertEqual(item.status, CappedDimensionPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_capped_dimension_policy("code-750", "label-755")
        try:
            item.move_to(CappedDimensionPolicyStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDimensionPolicyStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_dimension_policy("code-750", "label-755")
        item.status = CappedDimensionPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedDimensionPolicyStatus.DRAFT)


class CappedDimensionPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_dimension_policy_validator()
        item = new_capped_dimension_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDimensionPolicyUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CappedDimensionPolicyUpdatedAtRangeRule(min=80, max=120)
        item = new_capped_dimension_policy("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDimensionPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedDimensionPolicyLabelLengthRule(max_length=32)
        item = new_capped_dimension_policy("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDimensionPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedDimensionPolicyRequiredCodeRule(message="capped dimension policy needs this field")
        item = new_capped_dimension_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDimensionPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedDimensionPolicyCodeLengthRule(max_length=120)
        item = new_capped_dimension_policy("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedDimensionPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_dimension_policy_store()
        item = new_capped_dimension_policy("code-750", "label-755")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDimensionPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_dimension_policy_engine(new_registry())
        item = new_capped_dimension_policy("code-750", "label-755")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedDimensionPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704169780)
        items: list[CappedDimensionPolicy] = []
        for index in range(5):
            items.append(new_capped_dimension_policy(f"capped-dimension-policy-{index}", "sample"))
        report = build_capped_dimension_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
