"""Tests of primary idle cluster template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.preference.primary_idle_cluster_template import (
    PrimaryIdleClusterTemplateStatus,
    default_primary_idle_cluster_template_engine,
    new_memory_primary_idle_cluster_template_store,
    new_primary_idle_cluster_template,
    to_primary_idle_cluster_template_view,
    to_primary_idle_cluster_template_views,
)
from acme_data.kit.flags import new_registry


class PrimaryIdleClusterTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_idle_cluster_template("code-515", "label-344")
        self.assertEqual(item.status, PrimaryIdleClusterTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_idle_cluster_template("code-515", "label-344")
        try:
            item.move_to(PrimaryIdleClusterTemplateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIdleClusterTemplateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_idle_cluster_template("code-515", "label-344")
        item.status = PrimaryIdleClusterTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIdleClusterTemplateStatus.OPEN)


class MemoryPrimaryIdleClusterTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_idle_cluster_template_store()
        item = new_primary_idle_cluster_template("code-515", "label-344")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryIdleClusterTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_idle_cluster_template_engine(new_registry())
        item = new_primary_idle_cluster_template("code-515", "label-344")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryIdleClusterTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_idle_cluster_template("code-515", "label-344")
        view = to_primary_idle_cluster_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_idle_cluster_template_views([item, item])), 2, "views")
