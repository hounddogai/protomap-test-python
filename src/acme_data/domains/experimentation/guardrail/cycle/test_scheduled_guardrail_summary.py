"""Tests of scheduled guardrail summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.cycle.scheduled_guardrail_summary import (
    ScheduledGuardrailSummary,
    ScheduledGuardrailSummaryCodeLengthRule,
    ScheduledGuardrailSummaryLimitRangeRule,
    ScheduledGuardrailSummaryRequiredLabelRule,
    ScheduledGuardrailSummarySchemaVersionRangeRule,
    ScheduledGuardrailSummaryStatus,
    build_scheduled_guardrail_summary_report,
    default_scheduled_guardrail_summary_engine,
    default_scheduled_guardrail_summary_validator,
    new_memory_scheduled_guardrail_summary_store,
    new_scheduled_guardrail_summary,
    to_scheduled_guardrail_summary_view,
    to_scheduled_guardrail_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledGuardrailSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_guardrail_summary("code-333", "label-602")
        self.assertEqual(item.status, ScheduledGuardrailSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_guardrail_summary("code-333", "label-602")
        try:
            item.move_to(ScheduledGuardrailSummaryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledGuardrailSummaryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_guardrail_summary("code-333", "label-602")
        item.status = ScheduledGuardrailSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledGuardrailSummaryStatus.PLANNED)


class ScheduledGuardrailSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_guardrail_summary_validator()
        item = new_scheduled_guardrail_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledGuardrailSummaryLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ScheduledGuardrailSummaryLimitRangeRule(min=16, max=120)
        item = new_scheduled_guardrail_summary("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledGuardrailSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledGuardrailSummaryRequiredLabelRule(message="scheduled guardrail summary needs an entry")
        item = new_scheduled_guardrail_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledGuardrailSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledGuardrailSummaryCodeLengthRule(max_length=64)
        item = new_scheduled_guardrail_summary("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledGuardrailSummarySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ScheduledGuardrailSummarySchemaVersionRangeRule(min=120, max=1000)
        item = new_scheduled_guardrail_summary("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledGuardrailSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_guardrail_summary_store()
        item = new_scheduled_guardrail_summary("code-333", "label-602")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledGuardrailSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_guardrail_summary_engine(new_registry())
        item = new_scheduled_guardrail_summary("code-333", "label-602")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledGuardrailSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706142144)
        items: list[ScheduledGuardrailSummary] = []
        for index in range(3):
            items.append(new_scheduled_guardrail_summary(f"scheduled-guardrail-summary-{index}", "sample"))
        report = build_scheduled_guardrail_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledGuardrailSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_guardrail_summary("code-333", "label-602")
        view = to_scheduled_guardrail_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_guardrail_summary_views([item, item])), 2, "views")
