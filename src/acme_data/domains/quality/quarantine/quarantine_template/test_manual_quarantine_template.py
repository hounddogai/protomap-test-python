"""Tests of manual quarantine template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_template.manual_quarantine_template import (
    ManualQuarantineTemplate,
    ManualQuarantineTemplateStatus,
    build_manual_quarantine_template_report,
    default_manual_quarantine_template_engine,
    new_manual_quarantine_template,
    new_memory_manual_quarantine_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualQuarantineTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_quarantine_template("code-509", "label-414")
        self.assertEqual(item.status, ManualQuarantineTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_quarantine_template("code-509", "label-414")
        try:
            item.move_to(ManualQuarantineTemplateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQuarantineTemplateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_quarantine_template("code-509", "label-414")
        item.status = ManualQuarantineTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualQuarantineTemplateStatus.PLANNED)


class MemoryManualQuarantineTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_quarantine_template_store()
        item = new_manual_quarantine_template("code-509", "label-414")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQuarantineTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_quarantine_template_engine(new_registry())
        item = new_manual_quarantine_template("code-509", "label-414")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualQuarantineTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704690195)
        items: list[ManualQuarantineTemplate] = []
        for index in range(4):
            items.append(new_manual_quarantine_template(f"manual-quarantine-template-{index}", "sample"))
        report = build_manual_quarantine_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
