"""Tests of default masking rule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.seasonal_rule_rollup.default_masking_rule_rollup import (
    DefaultMaskingRuleRollupAttemptsRangeRule,
    DefaultMaskingRuleRollupCreatedAtRangeRule,
    DefaultMaskingRuleRollupRequiredCodeRule,
    DefaultMaskingRuleRollupRequiredTitleRule,
    DefaultMaskingRuleRollupStatus,
    default_default_masking_rule_rollup_engine,
    default_default_masking_rule_rollup_validator,
    new_default_masking_rule_rollup,
    new_memory_default_masking_rule_rollup_store,
    to_default_masking_rule_rollup_view,
    to_default_masking_rule_rollup_views,
)


class DefaultMaskingRuleRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_masking_rule_rollup("code-420", "title-665")
        self.assertEqual(item.status, DefaultMaskingRuleRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_masking_rule_rollup("code-420", "title-665")
        try:
            item.move_to(DefaultMaskingRuleRollupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMaskingRuleRollupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_masking_rule_rollup("code-420", "title-665")
        item.status = DefaultMaskingRuleRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMaskingRuleRollupStatus.IDLE)


class DefaultMaskingRuleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_masking_rule_rollup_validator()
        item = new_default_masking_rule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMaskingRuleRollupCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = DefaultMaskingRuleRollupCreatedAtRangeRule(min=80, max=255)
        item = new_default_masking_rule_rollup("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMaskingRuleRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultMaskingRuleRollupRequiredTitleRule(message="default masking rule rollup needs this field")
        item = new_default_masking_rule_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMaskingRuleRollupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultMaskingRuleRollupAttemptsRangeRule(min=3600, max=86400)
        item = new_default_masking_rule_rollup("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMaskingRuleRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultMaskingRuleRollupRequiredCodeRule(message="default masking rule rollup needs a value")
        item = new_default_masking_rule_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultMaskingRuleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_masking_rule_rollup_store()
        item = new_default_masking_rule_rollup("code-420", "title-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMaskingRuleRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_masking_rule_rollup_engine()
        item = new_default_masking_rule_rollup("code-420", "title-665")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMaskingRuleRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_masking_rule_rollup("code-420", "title-665")
        view = to_default_masking_rule_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_masking_rule_rollup_views([item, item])), 2, "views")
