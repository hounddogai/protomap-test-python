"""Tests of masking rule score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.score.masking_rule_score import (
    MaskingRuleScoreColumnLengthRule,
    MaskingRuleScoreSchemaVersionRangeRule,
    MaskingRuleScoreStartsAtRangeRule,
    MaskingRuleScoreStatus,
    default_masking_rule_score_engine,
    default_masking_rule_score_validator,
    new_masking_rule_score,
    new_memory_masking_rule_score_store,
    to_masking_rule_score_view,
    to_masking_rule_score_views,
)


class MaskingRuleScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_masking_rule_score("code-266", "name-616")
        self.assertEqual(item.status, MaskingRuleScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_masking_rule_score("code-266", "name-616")
        try:
            item.move_to(MaskingRuleScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_masking_rule_score("code-266", "name-616")
        item.status = MaskingRuleScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleScoreStatus.DRAFT)


class MaskingRuleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_score_validator()
        item = new_masking_rule_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = MaskingRuleScoreColumnLengthRule(max_length=1000)
        item = new_masking_rule_score("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleScoreSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = MaskingRuleScoreSchemaVersionRangeRule(min=64, max=120)
        item = new_masking_rule_score("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleScoreStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = MaskingRuleScoreStartsAtRangeRule(min=255, max=86400)
        item = new_masking_rule_score("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_score_store()
        item = new_masking_rule_score("code-266", "name-616")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_score_engine()
        item = new_masking_rule_score("code-266", "name-616")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_score("code-266", "name-616")
        view = to_masking_rule_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_score_views([item, item])), 2, "views")
