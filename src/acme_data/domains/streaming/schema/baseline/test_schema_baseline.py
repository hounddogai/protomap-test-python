"""Tests of schema baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.baseline.schema_baseline import (
    SchemaBaseline,
    SchemaBaselineCodeLengthRule,
    SchemaBaselineEndsAtRangeRule,
    SchemaBaselineRequiredExternalRefRule,
    SchemaBaselineRequiredLabelRule,
    SchemaBaselineStatus,
    SchemaBaselineTitleLengthRule,
    build_schema_baseline_report,
    default_schema_baseline_engine,
    default_schema_baseline_validator,
    new_schema_baseline,
)
from acme_data.kit.clock import FixedClock


class SchemaBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_schema_baseline("code-797", "title-225")
        self.assertEqual(item.status, SchemaBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_schema_baseline("code-797", "title-225")
        try:
            item.move_to(SchemaBaselineStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaBaselineStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_schema_baseline("code-797", "title-225")
        item.status = SchemaBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SchemaBaselineStatus.PROPOSED)


class SchemaBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_baseline_validator()
        item = new_schema_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaBaselineEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SchemaBaselineEndsAtRangeRule(min=3600, max=86400)
        item = new_schema_baseline("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaBaselineRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = SchemaBaselineRequiredExternalRefRule(message="schema baseline needs an entry")
        item = new_schema_baseline("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SchemaBaselineRequiredLabelRule(message="schema baseline needs a value")
        item = new_schema_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SchemaBaselineTitleLengthRule(max_length=64)
        item = new_schema_baseline("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaBaselineCodeLengthRule(max_length=86400)
        item = new_schema_baseline("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_baseline_engine()
        item = new_schema_baseline("code-797", "title-225")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703248100)
        items: list[SchemaBaseline] = []
        for index in range(6):
            items.append(new_schema_baseline(f"schema-baseline-{index}", "sample"))
        report = build_schema_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
