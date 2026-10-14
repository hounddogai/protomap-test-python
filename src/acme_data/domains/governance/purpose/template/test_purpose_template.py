"""Tests of purpose template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.template.purpose_template import (
    PurposeTemplateStatus,
    default_purpose_template_engine,
    new_memory_purpose_template_store,
    new_purpose_template,
    to_purpose_template_view,
    to_purpose_template_views,
)


class PurposeTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_purpose_template("code-308", "title-227")
        self.assertEqual(item.status, PurposeTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_purpose_template("code-308", "title-227")
        try:
            item.move_to(PurposeTemplateStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeTemplateStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_purpose_template("code-308", "title-227")
        item.status = PurposeTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PurposeTemplateStatus.NEW)


class MemoryPurposeTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_template_store()
        item = new_purpose_template("code-308", "title-227")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_template_engine()
        item = new_purpose_template("code-308", "title-227")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_template("code-308", "title-227")
        view = to_purpose_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_template_views([item, item])), 2, "views")
