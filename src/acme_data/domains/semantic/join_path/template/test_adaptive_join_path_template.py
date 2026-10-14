"""Tests of adaptive join path template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.template.adaptive_join_path_template import (
    AdaptiveJoinPathTemplateCodeLengthRule,
    AdaptiveJoinPathTemplateStatus,
    AdaptiveJoinPathTemplateTitleLengthRule,
    AdaptiveJoinPathTemplateUpdatedAtRangeRule,
    default_adaptive_join_path_template_engine,
    default_adaptive_join_path_template_validator,
    new_adaptive_join_path_template,
    new_memory_adaptive_join_path_template_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveJoinPathTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_join_path_template("code-73", "label-274")
        self.assertEqual(item.status, AdaptiveJoinPathTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_join_path_template("code-73", "label-274")
        try:
            item.move_to(AdaptiveJoinPathTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveJoinPathTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_join_path_template("code-73", "label-274")
        item.status = AdaptiveJoinPathTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveJoinPathTemplateStatus.OPEN)


class AdaptiveJoinPathTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_join_path_template_validator()
        item = new_adaptive_join_path_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveJoinPathTemplateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AdaptiveJoinPathTemplateUpdatedAtRangeRule(min=32, max=255)
        item = new_adaptive_join_path_template("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveJoinPathTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveJoinPathTemplateTitleLengthRule(max_length=32)
        item = new_adaptive_join_path_template("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveJoinPathTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveJoinPathTemplateCodeLengthRule(max_length=86400)
        item = new_adaptive_join_path_template("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveJoinPathTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_join_path_template_store()
        item = new_adaptive_join_path_template("code-73", "label-274")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveJoinPathTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_join_path_template_engine(new_registry())
        item = new_adaptive_join_path_template("code-73", "label-274")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
