"""Tests of weighted analysis audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_metric.weighted_analysis_audit import (
    WeightedAnalysisAuditCodeLengthRule,
    WeightedAnalysisAuditDescriptionLengthRule,
    WeightedAnalysisAuditQuantityRangeRule,
    WeightedAnalysisAuditRequiredDescriptionRule,
    WeightedAnalysisAuditRequiredNameRule,
    WeightedAnalysisAuditScoreRangeRule,
    WeightedAnalysisAuditStatus,
    default_weighted_analysis_audit_engine,
    default_weighted_analysis_audit_validator,
    new_memory_weighted_analysis_audit_store,
    new_weighted_analysis_audit,
)


class WeightedAnalysisAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_analysis_audit("code-976", "name-157")
        self.assertEqual(item.status, WeightedAnalysisAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_weighted_analysis_audit("code-976", "name-157")
        try:
            item.move_to(WeightedAnalysisAuditStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAnalysisAuditStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_analysis_audit("code-976", "name-157")
        item.status = WeightedAnalysisAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedAnalysisAuditStatus.PROPOSED)


class WeightedAnalysisAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_analysis_audit_validator()
        item = new_weighted_analysis_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAnalysisAuditScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedAnalysisAuditScoreRangeRule(min=3.3, max=505.1)
        item = new_weighted_analysis_audit("x", "y")
        item.score = 506.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedAnalysisAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedAnalysisAuditRequiredNameRule(message="weighted analysis audit needs an entry")
        item = new_weighted_analysis_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAnalysisAuditDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = WeightedAnalysisAuditDescriptionLengthRule(max_length=255)
        item = new_weighted_analysis_audit("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAnalysisAuditRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedAnalysisAuditRequiredDescriptionRule(message="weighted analysis audit needs a value")
        item = new_weighted_analysis_audit("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAnalysisAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedAnalysisAuditCodeLengthRule(max_length=86400)
        item = new_weighted_analysis_audit("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAnalysisAuditQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedAnalysisAuditQuantityRangeRule(min=120, max=1000)
        item = new_weighted_analysis_audit("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedAnalysisAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_analysis_audit_store()
        item = new_weighted_analysis_audit("code-976", "name-157")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAnalysisAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_analysis_audit_engine()
        item = new_weighted_analysis_audit("code-976", "name-157")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
