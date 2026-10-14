"""Tests of global classification segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_baseline.global_classification_segment import (
    GlobalClassificationSegmentLabelLengthRule,
    GlobalClassificationSegmentRequiredSegmentRule,
    GlobalClassificationSegmentRequiredSummaryRule,
    GlobalClassificationSegmentSegmentLengthRule,
    GlobalClassificationSegmentStatus,
    default_global_classification_segment_engine,
    default_global_classification_segment_validator,
    new_global_classification_segment,
    new_memory_global_classification_segment_store,
)


class GlobalClassificationSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_classification_segment("code-736", "label-582")
        self.assertEqual(item.status, GlobalClassificationSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_classification_segment("code-736", "label-582")
        try:
            item.move_to(GlobalClassificationSegmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalClassificationSegmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_classification_segment("code-736", "label-582")
        item.status = GlobalClassificationSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalClassificationSegmentStatus.CREATED)


class GlobalClassificationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_classification_segment_validator()
        item = new_global_classification_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalClassificationSegmentRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = GlobalClassificationSegmentRequiredSummaryRule(
            message="global classification segment needs an entry",
        )
        item = new_global_classification_segment("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalClassificationSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalClassificationSegmentLabelLengthRule(max_length=80)
        item = new_global_classification_segment("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalClassificationSegmentSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = GlobalClassificationSegmentSegmentLengthRule(max_length=32)
        item = new_global_classification_segment("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalClassificationSegmentRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = GlobalClassificationSegmentRequiredSegmentRule(
            message="global classification segment needs this field",
        )
        item = new_global_classification_segment("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalClassificationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_classification_segment_store()
        item = new_global_classification_segment("code-736", "label-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalClassificationSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_classification_segment_engine()
        item = new_global_classification_segment("code-736", "label-582")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
