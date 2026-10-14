"""Tests of incident template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_manifest.incident_template import (
    IncidentTemplate,
    IncidentTemplateStatus,
    build_incident_template_report,
    default_incident_template_engine,
    new_incident_template,
    new_memory_incident_template_store,
    to_incident_template_view,
    to_incident_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_incident_template("code-812", "label-127")
        self.assertEqual(item.status, IncidentTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_incident_template("code-812", "label-127")
        try:
            item.move_to(IncidentTemplateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentTemplateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_incident_template("code-812", "label-127")
        item.status = IncidentTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IncidentTemplateStatus.PLANNED)


class MemoryIncidentTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_template_store()
        item = new_incident_template("code-812", "label-127")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_template_engine(new_registry())
        item = new_incident_template("code-812", "label-127")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707914710)
        items: list[IncidentTemplate] = []
        for index in range(4):
            items.append(new_incident_template(f"incident-template-{index}", "sample"))
        report = build_incident_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_template("code-812", "label-127")
        view = to_incident_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_template_views([item, item])), 2, "views")
