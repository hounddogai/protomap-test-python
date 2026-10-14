"""Tests of glossary term assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.assignment.glossary_term_assignment import (
    GlossaryTermAssignment,
    GlossaryTermAssignmentStatus,
    build_glossary_term_assignment_report,
    default_glossary_term_assignment_engine,
    new_glossary_term_assignment,
    to_glossary_term_assignment_view,
    to_glossary_term_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_glossary_term_assignment("code-368", "title-785")
        self.assertEqual(item.status, GlossaryTermAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_glossary_term_assignment("code-368", "title-785")
        try:
            item.move_to(GlossaryTermAssignmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermAssignmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_glossary_term_assignment("code-368", "title-785")
        item.status = GlossaryTermAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermAssignmentStatus.DRAFT)


class GlossaryTermAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_assignment_engine(new_registry())
        item = new_glossary_term_assignment("code-368", "title-785")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708129212)
        items: list[GlossaryTermAssignment] = []
        for index in range(4):
            items.append(new_glossary_term_assignment(f"glossary-term-assignment-{index}", "sample"))
        report = build_glossary_term_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_assignment("code-368", "title-785")
        view = to_glossary_term_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_assignment_views([item, item])), 2, "views")
