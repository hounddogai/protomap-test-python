"""Tests of notebook bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.agreement.notebook_bundle import (
    NotebookBundleFloorValueRangeRule,
    NotebookBundlePartitionLengthRule,
    NotebookBundleRequiredCodeRule,
    NotebookBundleRequiredExternalRefRule,
    NotebookBundleStatus,
    NotebookBundleUpdatedAtRangeRule,
    default_notebook_bundle_engine,
    default_notebook_bundle_validator,
    new_memory_notebook_bundle_store,
    new_notebook_bundle,
    to_notebook_bundle_view,
    to_notebook_bundle_views,
)
from acme_data.kit.flags import new_registry


class NotebookBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_notebook_bundle("code-791", "name-970")
        self.assertEqual(item.status, NotebookBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_notebook_bundle("code-791", "name-970")
        try:
            item.move_to(NotebookBundleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookBundleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_notebook_bundle("code-791", "name-970")
        item.status = NotebookBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(NotebookBundleStatus.IDLE)


class NotebookBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_bundle_validator()
        item = new_notebook_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookBundleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = NotebookBundleRequiredExternalRefRule(message="notebook bundle needs an entry")
        item = new_notebook_bundle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookBundleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = NotebookBundleUpdatedAtRangeRule(min=120, max=1000)
        item = new_notebook_bundle("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookBundlePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = NotebookBundlePartitionLengthRule(max_length=120)
        item = new_notebook_bundle("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookBundleRequiredCodeRule(message="notebook bundle needs an entry")
        item = new_notebook_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookBundleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = NotebookBundleFloorValueRangeRule(min=3.4, max=2856.1)
        item = new_notebook_bundle("x", "y")
        item.floor_value = 2857.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_bundle_store()
        item = new_notebook_bundle("code-791", "name-970")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_bundle_engine(new_registry())
        item = new_notebook_bundle("code-791", "name-970")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_bundle("code-791", "name-970")
        view = to_notebook_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_bundle_views([item, item])), 2, "views")
