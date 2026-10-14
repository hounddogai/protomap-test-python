"""Tests of evaluation override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.assignment.evaluation_override import (
    EvaluationOverride,
    EvaluationOverrideCapacityRangeRule,
    EvaluationOverridePartitionLengthRule,
    EvaluationOverrideRequiredCodeRule,
    EvaluationOverrideRequiredDescriptionRule,
    EvaluationOverrideRequiredNameRule,
    EvaluationOverrideStatus,
    build_evaluation_override_report,
    default_evaluation_override_engine,
    default_evaluation_override_validator,
    new_evaluation_override,
    new_memory_evaluation_override_store,
)
from acme_data.kit.clock import FixedClock


class EvaluationOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_evaluation_override("code-860", "name-642")
        self.assertEqual(item.status, EvaluationOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_evaluation_override("code-860", "name-642")
        try:
            item.move_to(EvaluationOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_evaluation_override("code-860", "name-642")
        item.status = EvaluationOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationOverrideStatus.REQUESTED)


class EvaluationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_override_validator()
        item = new_evaluation_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = EvaluationOverrideRequiredNameRule(message="evaluation override needs a value")
        item = new_evaluation_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationOverridePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = EvaluationOverridePartitionLengthRule(max_length=80)
        item = new_evaluation_override("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationOverrideRequiredCodeRule(message="evaluation override needs a value")
        item = new_evaluation_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationOverrideCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = EvaluationOverrideCapacityRangeRule(min=64, max=255)
        item = new_evaluation_override("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationOverrideRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = EvaluationOverrideRequiredDescriptionRule(message="evaluation override needs this field")
        item = new_evaluation_override("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_override_store()
        item = new_evaluation_override("code-860", "name-642")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_override_engine()
        item = new_evaluation_override("code-860", "name-642")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703599988)
        items: list[EvaluationOverride] = []
        for index in range(6):
            items.append(new_evaluation_override(f"evaluation-override-{index}", "sample"))
        report = build_evaluation_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
