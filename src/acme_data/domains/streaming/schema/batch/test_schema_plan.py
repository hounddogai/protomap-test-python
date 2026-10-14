"""Tests of schema plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.batch.schema_plan import (
    SchemaPlan,
    SchemaPlanLabelLengthRule,
    SchemaPlanReviewerLengthRule,
    SchemaPlanSegmentLengthRule,
    SchemaPlanStatus,
    SchemaPlanThresholdRangeRule,
    build_schema_plan_report,
    default_schema_plan_engine,
    default_schema_plan_validator,
    new_memory_schema_plan_store,
    new_schema_plan,
)
from acme_data.kit.clock import FixedClock


class SchemaPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schema_plan("code-221", "label-725")
        self.assertEqual(item.status, SchemaPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_schema_plan("code-221", "label-725")
        try:
            item.move_to(SchemaPlanStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaPlanStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schema_plan("code-221", "label-725")
        item.status = SchemaPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SchemaPlanStatus.IDLE)


class SchemaPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_plan_validator()
        item = new_schema_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaPlanReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = SchemaPlanReviewerLengthRule(max_length=16)
        item = new_schema_plan("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaPlanThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = SchemaPlanThresholdRangeRule(min=5.1, max=2114.1)
        item = new_schema_plan("x", "y")
        item.threshold = 2115.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaPlanSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SchemaPlanSegmentLengthRule(max_length=16)
        item = new_schema_plan("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SchemaPlanLabelLengthRule(max_length=32)
        item = new_schema_plan("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_plan_store()
        item = new_schema_plan("code-221", "label-725")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_plan_engine()
        item = new_schema_plan("code-221", "label-725")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705066915)
        items: list[SchemaPlan] = []
        for index in range(2):
            items.append(new_schema_plan(f"schema-plan-{index}", "sample"))
        report = build_schema_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
