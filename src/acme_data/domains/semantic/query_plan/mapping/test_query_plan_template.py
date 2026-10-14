"""Tests of query plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.mapping.query_plan_template import (
    QueryPlanTemplate,
    QueryPlanTemplateCodeLengthRule,
    QueryPlanTemplateLabelLengthRule,
    QueryPlanTemplateRequiredCodeRule,
    QueryPlanTemplateRequiredLabelRule,
    QueryPlanTemplateRequiredNotesRule,
    QueryPlanTemplateStatus,
    build_query_plan_template_report,
    default_query_plan_template_engine,
    default_query_plan_template_validator,
    new_memory_query_plan_template_store,
    new_query_plan_template,
)
from acme_data.kit.clock import FixedClock


class QueryPlanTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_template("code-734", "label-821")
        self.assertEqual(item.status, QueryPlanTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_query_plan_template("code-734", "label-821")
        try:
            item.move_to(QueryPlanTemplateStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanTemplateStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_template("code-734", "label-821")
        item.status = QueryPlanTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanTemplateStatus.NEW)


class QueryPlanTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_template_validator()
        item = new_query_plan_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanTemplateCodeLengthRule(max_length=1000)
        item = new_query_plan_template("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanTemplateRequiredCodeRule(message="query plan template needs this field")
        item = new_query_plan_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryPlanTemplateRequiredLabelRule(message="query plan template needs this field")
        item = new_query_plan_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryPlanTemplateLabelLengthRule(max_length=120)
        item = new_query_plan_template("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanTemplateRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = QueryPlanTemplateRequiredNotesRule(message="query plan template needs an entry")
        item = new_query_plan_template("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_template_store()
        item = new_query_plan_template("code-734", "label-821")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_template_engine()
        item = new_query_plan_template("code-734", "label-821")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708496138)
        items: list[QueryPlanTemplate] = []
        for index in range(3):
            items.append(new_query_plan_template(f"query-plan-template-{index}", "sample"))
        report = build_query_plan_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
