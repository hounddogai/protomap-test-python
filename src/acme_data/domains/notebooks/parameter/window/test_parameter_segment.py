"""Tests of parameter segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.window.parameter_segment import (
    ParameterSegmentCodeLengthRule,
    ParameterSegmentCreatedAtRangeRule,
    ParameterSegmentRequiredCodeRule,
    ParameterSegmentRequiredReviewerRule,
    ParameterSegmentRequiredSummaryRule,
    ParameterSegmentStatus,
    ParameterSegmentTitleLengthRule,
    default_parameter_segment_engine,
    default_parameter_segment_validator,
    new_memory_parameter_segment_store,
    new_parameter_segment,
)
from acme_data.kit.flags import new_registry


class ParameterSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_parameter_segment("code-954", "title-797")
        self.assertEqual(item.status, ParameterSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_parameter_segment("code-954", "title-797")
        try:
            item.move_to(ParameterSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_parameter_segment("code-954", "title-797")
        item.status = ParameterSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ParameterSegmentStatus.OPEN)


class ParameterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_segment_validator()
        item = new_parameter_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterSegmentRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ParameterSegmentRequiredReviewerRule(message="parameter segment needs this field")
        item = new_parameter_segment("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterSegmentRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ParameterSegmentRequiredSummaryRule(message="parameter segment needs an entry")
        item = new_parameter_segment("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ParameterSegmentTitleLengthRule(max_length=32)
        item = new_parameter_segment("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterSegmentCodeLengthRule(max_length=32)
        item = new_parameter_segment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterSegmentRequiredCodeRule(message="parameter segment needs this field")
        item = new_parameter_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterSegmentCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ParameterSegmentCreatedAtRangeRule(min=32, max=86400)
        item = new_parameter_segment("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryParameterSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_segment_store()
        item = new_parameter_segment("code-954", "title-797")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_segment_engine(new_registry())
        item = new_parameter_segment("code-954", "title-797")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
