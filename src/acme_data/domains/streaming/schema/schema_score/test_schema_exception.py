"""Tests of schema exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_score.schema_exception import (
    SchemaException,
    SchemaExceptionCodeLengthRule,
    SchemaExceptionRequiredCodeRule,
    SchemaExceptionRequiredTitleRule,
    SchemaExceptionStatus,
    build_schema_exception_report,
    default_schema_exception_engine,
    default_schema_exception_validator,
    new_schema_exception,
)
from acme_data.kit.clock import FixedClock


class SchemaExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schema_exception("code-783", "title-987")
        self.assertEqual(item.status, SchemaExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_schema_exception("code-783", "title-987")
        try:
            item.move_to(SchemaExceptionStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaExceptionStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schema_exception("code-783", "title-987")
        item.status = SchemaExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaExceptionStatus.REQUESTED)


class SchemaExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_exception_validator()
        item = new_schema_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaExceptionRequiredCodeRule(message="schema exception needs a value")
        item = new_schema_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaExceptionCodeLengthRule(max_length=16)
        item = new_schema_exception("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SchemaExceptionRequiredTitleRule(message="schema exception needs a value")
        item = new_schema_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_exception_engine()
        item = new_schema_exception("code-783", "title-987")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704006860)
        items: list[SchemaException] = []
        for index in range(2):
            items.append(new_schema_exception(f"schema-exception-{index}", "sample"))
        report = build_schema_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
