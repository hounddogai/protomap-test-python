"""Tests of shadow template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.plan.shadow_template import (
    ShadowTemplateStatus,
    default_shadow_template_engine,
    new_shadow_template,
    to_shadow_template_view,
    to_shadow_template_views,
)


class ShadowTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_shadow_template("code-957", "name-965")
        self.assertEqual(item.status, ShadowTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_shadow_template("code-957", "name-965")
        try:
            item.move_to(ShadowTemplateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowTemplateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_shadow_template("code-957", "name-965")
        item.status = ShadowTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ShadowTemplateStatus.NEW)


class ShadowTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_template_engine()
        item = new_shadow_template("code-957", "name-965")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_template("code-957", "name-965")
        view = to_shadow_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_template_views([item, item])), 2, "views")
