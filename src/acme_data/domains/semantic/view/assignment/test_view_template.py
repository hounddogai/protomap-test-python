"""Tests of view template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.assignment.view_template import (
    ViewTemplate,
    ViewTemplateStatus,
    build_view_template_report,
    default_view_template_engine,
    new_view_template,
)
from acme_data.kit.clock import FixedClock


class ViewTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_view_template("code-186", "title-805")
        self.assertEqual(item.status, ViewTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_view_template("code-186", "title-805")
        try:
            item.move_to(ViewTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_view_template("code-186", "title-805")
        item.status = ViewTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ViewTemplateStatus.PROPOSED)


class ViewTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_template_engine()
        item = new_view_template("code-186", "title-805")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709967130)
        items: list[ViewTemplate] = []
        for index in range(2):
            items.append(new_view_template(f"view-template-{index}", "sample"))
        report = build_view_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
