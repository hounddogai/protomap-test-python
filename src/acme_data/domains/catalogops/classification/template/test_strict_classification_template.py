"""Tests of strict classification template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.template.strict_classification_template import (
    StrictClassificationTemplateStatus,
    default_strict_classification_template_engine,
    new_memory_strict_classification_template_store,
    new_strict_classification_template,
    to_strict_classification_template_view,
    to_strict_classification_template_views,
)
from acme_data.kit.flags import new_registry


class StrictClassificationTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_classification_template("code-314", "title-550")
        self.assertEqual(item.status, StrictClassificationTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_classification_template("code-314", "title-550")
        try:
            item.move_to(StrictClassificationTemplateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictClassificationTemplateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_classification_template("code-314", "title-550")
        item.status = StrictClassificationTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictClassificationTemplateStatus.NEW)


class MemoryStrictClassificationTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_classification_template_store()
        item = new_strict_classification_template("code-314", "title-550")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictClassificationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_classification_template_engine(new_registry())
        item = new_strict_classification_template("code-314", "title-550")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictClassificationTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_classification_template("code-314", "title-550")
        view = to_strict_classification_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_classification_template_views([item, item])), 2, "views")
