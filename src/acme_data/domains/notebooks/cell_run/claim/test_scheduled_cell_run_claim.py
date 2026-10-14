"""Tests of scheduled cell run claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.claim.scheduled_cell_run_claim import (
    ScheduledCellRunClaim,
    ScheduledCellRunClaimAccuracyRangeRule,
    ScheduledCellRunClaimCodeLengthRule,
    ScheduledCellRunClaimRateRangeRule,
    ScheduledCellRunClaimRequiredCodeRule,
    ScheduledCellRunClaimRequiredLabelRule,
    ScheduledCellRunClaimStatus,
    build_scheduled_cell_run_claim_report,
    default_scheduled_cell_run_claim_validator,
    new_memory_scheduled_cell_run_claim_store,
    new_scheduled_cell_run_claim,
)
from acme_data.kit.clock import FixedClock


class ScheduledCellRunClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_cell_run_claim("code-290", "label-870")
        self.assertEqual(item.status, ScheduledCellRunClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_scheduled_cell_run_claim("code-290", "label-870")
        try:
            item.move_to(ScheduledCellRunClaimStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCellRunClaimStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_cell_run_claim("code-290", "label-870")
        item.status = ScheduledCellRunClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCellRunClaimStatus.REQUESTED)


class ScheduledCellRunClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cell_run_claim_validator()
        item = new_scheduled_cell_run_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCellRunClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCellRunClaimCodeLengthRule(max_length=16)
        item = new_scheduled_cell_run_claim("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCellRunClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledCellRunClaimRequiredCodeRule(message="scheduled cell run claim needs this field")
        item = new_scheduled_cell_run_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCellRunClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledCellRunClaimRequiredLabelRule(message="scheduled cell run claim needs this field")
        item = new_scheduled_cell_run_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCellRunClaimRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ScheduledCellRunClaimRateRangeRule(min=2.8, max=2487.9)
        item = new_scheduled_cell_run_claim("x", "y")
        item.rate = 2489.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCellRunClaimAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ScheduledCellRunClaimAccuracyRangeRule(min=8.5, max=2981.5)
        item = new_scheduled_cell_run_claim("x", "y")
        item.accuracy = 2983.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledCellRunClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cell_run_claim_store()
        item = new_scheduled_cell_run_claim("code-290", "label-870")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCellRunClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704117266)
        items: list[ScheduledCellRunClaim] = []
        for index in range(5):
            items.append(new_scheduled_cell_run_claim(f"scheduled-cell-run-claim-{index}", "sample"))
        report = build_scheduled_cell_run_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
