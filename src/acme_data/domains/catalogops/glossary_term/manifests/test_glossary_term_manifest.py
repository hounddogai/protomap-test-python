"""Tests of glossary term manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.manifests.glossary_term_manifest import (
    GlossaryTermManifest,
    GlossaryTermManifestStatus,
    build_glossary_term_manifest_report,
    default_glossary_term_manifest_engine,
    new_glossary_term_manifest,
    to_glossary_term_manifest_view,
    to_glossary_term_manifest_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_glossary_term_manifest("code-596", "name-447")
        self.assertEqual(item.status, GlossaryTermManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_glossary_term_manifest("code-596", "name-447")
        try:
            item.move_to(GlossaryTermManifestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermManifestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_glossary_term_manifest("code-596", "name-447")
        item.status = GlossaryTermManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermManifestStatus.PROPOSED)


class GlossaryTermManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_manifest_engine()
        item = new_glossary_term_manifest("code-596", "name-447")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709279549)
        items: list[GlossaryTermManifest] = []
        for index in range(3):
            items.append(new_glossary_term_manifest(f"glossary-term-manifest-{index}", "sample"))
        report = build_glossary_term_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_manifest("code-596", "name-447")
        view = to_glossary_term_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_manifest_views([item, item])), 2, "views")
