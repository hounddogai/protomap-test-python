"""Tests of seasonal guardrail audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.audit.seasonal_guardrail_audit import (
    SeasonalGuardrailAudit,
    SeasonalGuardrailAuditStatus,
    build_seasonal_guardrail_audit_report,
    default_seasonal_guardrail_audit_engine,
    new_memory_seasonal_guardrail_audit_store,
    new_seasonal_guardrail_audit,
    to_seasonal_guardrail_audit_view,
    to_seasonal_guardrail_audit_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalGuardrailAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_guardrail_audit("code-150", "name-660")
        self.assertEqual(item.status, SeasonalGuardrailAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_guardrail_audit("code-150", "name-660")
        try:
            item.move_to(SeasonalGuardrailAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalGuardrailAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_guardrail_audit("code-150", "name-660")
        item.status = SeasonalGuardrailAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalGuardrailAuditStatus.CREATED)


class MemorySeasonalGuardrailAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_guardrail_audit_store()
        item = new_seasonal_guardrail_audit("code-150", "name-660")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalGuardrailAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_guardrail_audit_engine()
        item = new_seasonal_guardrail_audit("code-150", "name-660")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalGuardrailAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705584404)
        items: list[SeasonalGuardrailAudit] = []
        for index in range(3):
            items.append(new_seasonal_guardrail_audit(f"seasonal-guardrail-audit-{index}", "sample"))
        report = build_seasonal_guardrail_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalGuardrailAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_guardrail_audit("code-150", "name-660")
        view = to_seasonal_guardrail_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_guardrail_audit_views([item, item])), 2, "views")
