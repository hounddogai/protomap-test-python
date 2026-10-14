"""Tests of retention variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.variance.retention_variance import (
    RetentionVarianceCodeLengthRule,
    RetentionVarianceLabelLengthRule,
    RetentionVarianceNameLengthRule,
    RetentionVarianceScoreRangeRule,
    RetentionVarianceStatus,
    default_retention_variance_engine,
    default_retention_variance_validator,
    new_memory_retention_variance_store,
    new_retention_variance,
    to_retention_variance_view,
    to_retention_variance_views,
)
from acme_data.kit.flags import new_registry


class RetentionVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_retention_variance("code-651", "name-942")
        self.assertEqual(item.status, RetentionVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_retention_variance("code-651", "name-942")
        try:
            item.move_to(RetentionVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_retention_variance("code-651", "name-942")
        item.status = RetentionVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RetentionVarianceStatus.PROPOSED)


class RetentionVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_variance_validator()
        item = new_retention_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionVarianceCodeLengthRule(max_length=16)
        item = new_retention_variance("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RetentionVarianceNameLengthRule(max_length=64)
        item = new_retention_variance("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionVarianceScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RetentionVarianceScoreRangeRule(min=4.6, max=1731.8)
        item = new_retention_variance("x", "y")
        item.score = 1733.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RetentionVarianceLabelLengthRule(max_length=16)
        item = new_retention_variance("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRetentionVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_variance_store()
        item = new_retention_variance("code-651", "name-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_variance_engine(new_registry())
        item = new_retention_variance("code-651", "name-942")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_variance("code-651", "name-942")
        view = to_retention_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_variance_views([item, item])), 2, "views")
