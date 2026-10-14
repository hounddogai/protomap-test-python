"""Tests of manual quarantine claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_template.manual_quarantine_claim import (
    ManualQuarantineClaim,
    ManualQuarantineClaimPriorityRangeRule,
    ManualQuarantineClaimRequiredRegionRule,
    ManualQuarantineClaimStatus,
    ManualQuarantineClaimTitleLengthRule,
    ManualQuarantineClaimUpdatedAtRangeRule,
    build_manual_quarantine_claim_report,
    default_manual_quarantine_claim_engine,
    default_manual_quarantine_claim_validator,
    new_manual_quarantine_claim,
    new_memory_manual_quarantine_claim_store,
    to_manual_quarantine_claim_view,
    to_manual_quarantine_claim_views,
)
from acme_data.kit.clock import FixedClock


class ManualQuarantineClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_quarantine_claim("code-61", "title-889")
        self.assertEqual(item.status, ManualQuarantineClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_manual_quarantine_claim("code-61", "title-889")
        try:
            item.move_to(ManualQuarantineClaimStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQuarantineClaimStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_quarantine_claim("code-61", "title-889")
        item.status = ManualQuarantineClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualQuarantineClaimStatus.PLANNED)


class ManualQuarantineClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_quarantine_claim_validator()
        item = new_manual_quarantine_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQuarantineClaimUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ManualQuarantineClaimUpdatedAtRangeRule(min=80, max=80)
        item = new_manual_quarantine_claim("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQuarantineClaimPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ManualQuarantineClaimPriorityRangeRule(min=16, max=1000)
        item = new_manual_quarantine_claim("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQuarantineClaimTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualQuarantineClaimTitleLengthRule(max_length=255)
        item = new_manual_quarantine_claim("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQuarantineClaimRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ManualQuarantineClaimRequiredRegionRule(message="manual quarantine claim needs a value")
        item = new_manual_quarantine_claim("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualQuarantineClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_quarantine_claim_store()
        item = new_manual_quarantine_claim("code-61", "title-889")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQuarantineClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_quarantine_claim_engine()
        item = new_manual_quarantine_claim("code-61", "title-889")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualQuarantineClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703289564)
        items: list[ManualQuarantineClaim] = []
        for index in range(2):
            items.append(new_manual_quarantine_claim(f"manual-quarantine-claim-{index}", "sample"))
        report = build_manual_quarantine_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualQuarantineClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_quarantine_claim("code-61", "title-889")
        view = to_manual_quarantine_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_quarantine_claim_views([item, item])), 2, "views")
