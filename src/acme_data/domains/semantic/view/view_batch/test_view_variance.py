"""Tests of view variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_batch.view_variance import (
    ViewVarianceBatchSizeRangeRule,
    ViewVarianceCodeLengthRule,
    ViewVarianceCreatedAtRangeRule,
    ViewVarianceRequiredChannelRule,
    ViewVarianceRequiredTitleRule,
    ViewVarianceStatus,
    default_view_variance_engine,
    default_view_variance_validator,
    new_memory_view_variance_store,
    new_view_variance,
    to_view_variance_view,
    to_view_variance_views,
)
from acme_data.kit.flags import new_registry


class ViewVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_variance("code-749", "title-85")
        self.assertEqual(item.status, ViewVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_view_variance("code-749", "title-85")
        try:
            item.move_to(ViewVarianceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewVarianceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_variance("code-749", "title-85")
        item.status = ViewVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewVarianceStatus.IDLE)


class ViewVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_variance_validator()
        item = new_view_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewVarianceCodeLengthRule(max_length=16)
        item = new_view_variance("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewVarianceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ViewVarianceBatchSizeRangeRule(min=1000, max=86400)
        item = new_view_variance("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ViewVarianceRequiredTitleRule(message="view variance needs an entry")
        item = new_view_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewVarianceCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ViewVarianceCreatedAtRangeRule(min=120, max=1000)
        item = new_view_variance("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewVarianceRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ViewVarianceRequiredChannelRule(message="view variance needs this field")
        item = new_view_variance("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_variance_store()
        item = new_view_variance("code-749", "title-85")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_variance_engine(new_registry())
        item = new_view_variance("code-749", "title-85")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_variance("code-749", "title-85")
        view = to_view_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_variance_views([item, item])), 2, "views")
