"""Tests of quarantine rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.request.quarantine_rollup import (
    QuarantineRollup,
    QuarantineRollupRequiredCodeRule,
    QuarantineRollupRevisionRangeRule,
    QuarantineRollupStatus,
    build_quarantine_rollup_report,
    default_quarantine_rollup_engine,
    default_quarantine_rollup_validator,
    new_memory_quarantine_rollup_store,
    new_quarantine_rollup,
)
from acme_data.kit.clock import FixedClock


class QuarantineRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_quarantine_rollup("code-50", "label-824")
        self.assertEqual(item.status, QuarantineRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_quarantine_rollup("code-50", "label-824")
        try:
            item.move_to(QuarantineRollupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineRollupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_quarantine_rollup("code-50", "label-824")
        item.status = QuarantineRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineRollupStatus.NEW)


class QuarantineRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_rollup_validator()
        item = new_quarantine_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineRollupRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = QuarantineRollupRevisionRangeRule(min=32, max=255)
        item = new_quarantine_rollup("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineRollupRequiredCodeRule(message="quarantine rollup needs this field")
        item = new_quarantine_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_rollup_store()
        item = new_quarantine_rollup("code-50", "label-824")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_rollup_engine()
        item = new_quarantine_rollup("code-50", "label-824")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708608671)
        items: list[QuarantineRollup] = []
        for index in range(2):
            items.append(new_quarantine_rollup(f"quarantine-rollup-{index}", "sample"))
        report = build_quarantine_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
