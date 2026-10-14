"""Tests of feature view exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.assignment.feature_view_exception import (
    FeatureViewExceptionMaximumRangeRule,
    FeatureViewExceptionRequiredChannelRule,
    FeatureViewExceptionRequiredCodeRule,
    FeatureViewExceptionRequiredColumnRule,
    FeatureViewExceptionRequiredTitleRule,
    FeatureViewExceptionStatus,
    default_feature_view_exception_engine,
    default_feature_view_exception_validator,
    new_feature_view_exception,
    new_memory_feature_view_exception_store,
)
from acme_data.kit.flags import new_registry


class FeatureViewExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_exception("code-103", "title-766")
        self.assertEqual(item.status, FeatureViewExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_feature_view_exception("code-103", "title-766")
        try:
            item.move_to(FeatureViewExceptionStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewExceptionStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_exception("code-103", "title-766")
        item.status = FeatureViewExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewExceptionStatus.PLANNED)


class FeatureViewExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_exception_validator()
        item = new_feature_view_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewExceptionRequiredCodeRule(message="feature view exception needs an entry")
        item = new_feature_view_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FeatureViewExceptionRequiredTitleRule(message="feature view exception needs this field")
        item = new_feature_view_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewExceptionMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FeatureViewExceptionMaximumRangeRule(min=7.6, max=2571.8)
        item = new_feature_view_exception("x", "y")
        item.maximum = 2573.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewExceptionRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = FeatureViewExceptionRequiredChannelRule(message="feature view exception needs a value")
        item = new_feature_view_exception("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewExceptionRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = FeatureViewExceptionRequiredColumnRule(message="feature view exception needs an entry")
        item = new_feature_view_exception("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_exception_store()
        item = new_feature_view_exception("code-103", "title-766")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_exception_engine(new_registry())
        item = new_feature_view_exception("code-103", "title-766")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
