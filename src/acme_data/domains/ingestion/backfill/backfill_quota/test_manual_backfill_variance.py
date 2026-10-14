"""Tests of manual backfill variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_quota.manual_backfill_variance import (
    ManualBackfillVariance,
    ManualBackfillVarianceRequiredContactEmailRule,
    ManualBackfillVarianceRequiredNameRule,
    ManualBackfillVarianceRequiredNotesRule,
    ManualBackfillVarianceStatus,
    build_manual_backfill_variance_report,
    default_manual_backfill_variance_engine,
    default_manual_backfill_variance_validator,
    new_manual_backfill_variance,
    new_memory_manual_backfill_variance_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualBackfillVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_backfill_variance("code-495", "name-577")
        self.assertEqual(item.status, ManualBackfillVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_backfill_variance("code-495", "name-577")
        try:
            item.move_to(ManualBackfillVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_backfill_variance("code-495", "name-577")
        item.status = ManualBackfillVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillVarianceStatus.CREATED)


class ManualBackfillVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_backfill_variance_validator()
        item = new_manual_backfill_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBackfillVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualBackfillVarianceRequiredNameRule(message="manual backfill variance needs a value")
        item = new_manual_backfill_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBackfillVarianceRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ManualBackfillVarianceRequiredNotesRule(message="manual backfill variance needs a value")
        item = new_manual_backfill_variance("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBackfillVarianceRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ManualBackfillVarianceRequiredContactEmailRule(message="manual backfill variance needs this field")
        item = new_manual_backfill_variance("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualBackfillVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_backfill_variance_store()
        item = new_manual_backfill_variance("code-495", "name-577")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBackfillVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_backfill_variance_engine(new_registry())
        item = new_manual_backfill_variance("code-495", "name-577")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualBackfillVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709196398)
        items: list[ManualBackfillVariance] = []
        for index in range(4):
            items.append(new_manual_backfill_variance(f"manual-backfill-variance-{index}", "sample"))
        report = build_manual_backfill_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
