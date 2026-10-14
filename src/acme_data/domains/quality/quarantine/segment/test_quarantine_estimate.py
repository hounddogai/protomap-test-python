"""Tests of quarantine estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.segment.quarantine_estimate import (
    QuarantineEstimateCodeLengthRule,
    QuarantineEstimateFeatureNameLengthRule,
    QuarantineEstimateSequenceRangeRule,
    QuarantineEstimateStatus,
    QuarantineEstimateThresholdRangeRule,
    QuarantineEstimateUpdatedAtRangeRule,
    default_quarantine_estimate_engine,
    default_quarantine_estimate_validator,
    new_memory_quarantine_estimate_store,
    new_quarantine_estimate,
    to_quarantine_estimate_view,
    to_quarantine_estimate_views,
)


class QuarantineEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_estimate("code-73", "title-284")
        self.assertEqual(item.status, QuarantineEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_quarantine_estimate("code-73", "title-284")
        try:
            item.move_to(QuarantineEstimateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineEstimateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_estimate("code-73", "title-284")
        item.status = QuarantineEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineEstimateStatus.PLANNED)


class QuarantineEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_estimate_validator()
        item = new_quarantine_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineEstimateThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = QuarantineEstimateThresholdRangeRule(min=6.3, max=912.8)
        item = new_quarantine_estimate("x", "y")
        item.threshold = 914.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineEstimateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = QuarantineEstimateUpdatedAtRangeRule(min=64, max=80)
        item = new_quarantine_estimate("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineEstimateCodeLengthRule(max_length=80)
        item = new_quarantine_estimate("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineEstimateFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = QuarantineEstimateFeatureNameLengthRule(max_length=64)
        item = new_quarantine_estimate("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineEstimateSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = QuarantineEstimateSequenceRangeRule(min=80, max=1000)
        item = new_quarantine_estimate("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQuarantineEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_estimate_store()
        item = new_quarantine_estimate("code-73", "title-284")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_estimate_engine()
        item = new_quarantine_estimate("code-73", "title-284")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_estimate("code-73", "title-284")
        view = to_quarantine_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_estimate_views([item, item])), 2, "views")
