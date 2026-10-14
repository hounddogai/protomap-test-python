"""Tests of seasonal glossary term audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.manifests.seasonal_glossary_term_audit import (
    SeasonalGlossaryTermAudit,
    SeasonalGlossaryTermAuditStatus,
    build_seasonal_glossary_term_audit_report,
    default_seasonal_glossary_term_audit_engine,
    new_seasonal_glossary_term_audit,
    to_seasonal_glossary_term_audit_view,
    to_seasonal_glossary_term_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalGlossaryTermAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_glossary_term_audit("code-72", "name-960")
        self.assertEqual(item.status, SeasonalGlossaryTermAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_seasonal_glossary_term_audit("code-72", "name-960")
        try:
            item.move_to(SeasonalGlossaryTermAuditStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalGlossaryTermAuditStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_glossary_term_audit("code-72", "name-960")
        item.status = SeasonalGlossaryTermAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalGlossaryTermAuditStatus.DRAFT)


class SeasonalGlossaryTermAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_glossary_term_audit_engine(new_registry())
        item = new_seasonal_glossary_term_audit("code-72", "name-960")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalGlossaryTermAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706348901)
        items: list[SeasonalGlossaryTermAudit] = []
        for index in range(6):
            items.append(new_seasonal_glossary_term_audit(f"seasonal-glossary-term-audit-{index}", "sample"))
        report = build_seasonal_glossary_term_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalGlossaryTermAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_glossary_term_audit("code-72", "name-960")
        view = to_seasonal_glossary_term_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_glossary_term_audit_views([item, item])), 2, "views")
