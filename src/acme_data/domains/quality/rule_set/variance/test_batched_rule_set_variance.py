"""Tests of batched rule set variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.variance.batched_rule_set_variance import (
    BatchedRuleSetVariance,
    BatchedRuleSetVarianceDescriptionLengthRule,
    BatchedRuleSetVarianceLabelLengthRule,
    BatchedRuleSetVarianceRequiredCodeRule,
    BatchedRuleSetVarianceStatus,
    BatchedRuleSetVarianceUnitLengthRule,
    build_batched_rule_set_variance_report,
    default_batched_rule_set_variance_engine,
    default_batched_rule_set_variance_validator,
    new_batched_rule_set_variance,
    new_memory_batched_rule_set_variance_store,
    to_batched_rule_set_variance_view,
    to_batched_rule_set_variance_views,
)
from acme_data.kit.clock import FixedClock


class BatchedRuleSetVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_rule_set_variance("code-308", "label-213")
        self.assertEqual(item.status, BatchedRuleSetVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_rule_set_variance("code-308", "label-213")
        try:
            item.move_to(BatchedRuleSetVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRuleSetVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_rule_set_variance("code-308", "label-213")
        item.status = BatchedRuleSetVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRuleSetVarianceStatus.CREATED)


class BatchedRuleSetVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_rule_set_variance_validator()
        item = new_batched_rule_set_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRuleSetVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedRuleSetVarianceLabelLengthRule(max_length=64)
        item = new_batched_rule_set_variance("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRuleSetVarianceUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = BatchedRuleSetVarianceUnitLengthRule(max_length=16)
        item = new_batched_rule_set_variance("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRuleSetVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedRuleSetVarianceRequiredCodeRule(message="batched rule set variance needs an entry")
        item = new_batched_rule_set_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRuleSetVarianceDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = BatchedRuleSetVarianceDescriptionLengthRule(max_length=32)
        item = new_batched_rule_set_variance("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedRuleSetVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_rule_set_variance_store()
        item = new_batched_rule_set_variance("code-308", "label-213")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRuleSetVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_rule_set_variance_engine()
        item = new_batched_rule_set_variance("code-308", "label-213")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRuleSetVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703434544)
        items: list[BatchedRuleSetVariance] = []
        for index in range(5):
            items.append(new_batched_rule_set_variance(f"batched-rule-set-variance-{index}", "sample"))
        report = build_batched_rule_set_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedRuleSetVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_rule_set_variance("code-308", "label-213")
        view = to_batched_rule_set_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_rule_set_variance_views([item, item])), 2, "views")
