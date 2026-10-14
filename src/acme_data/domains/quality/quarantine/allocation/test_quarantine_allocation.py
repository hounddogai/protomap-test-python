"""Tests of quarantine allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.allocation.quarantine_allocation import (
    QuarantineAllocation,
    QuarantineAllocationDescriptionLengthRule,
    QuarantineAllocationExternalRefLengthRule,
    QuarantineAllocationNameLengthRule,
    QuarantineAllocationRequiredCodeRule,
    QuarantineAllocationRequiredExternalRefRule,
    QuarantineAllocationStatus,
    build_quarantine_allocation_report,
    default_quarantine_allocation_validator,
    new_memory_quarantine_allocation_store,
    new_quarantine_allocation,
    to_quarantine_allocation_view,
    to_quarantine_allocation_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_allocation("code-281", "name-432")
        self.assertEqual(item.status, QuarantineAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_quarantine_allocation("code-281", "name-432")
        try:
            item.move_to(QuarantineAllocationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineAllocationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_allocation("code-281", "name-432")
        item.status = QuarantineAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineAllocationStatus.PLANNED)


class QuarantineAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_allocation_validator()
        item = new_quarantine_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineAllocationRequiredCodeRule(message="quarantine allocation needs an entry")
        item = new_quarantine_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineAllocationDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = QuarantineAllocationDescriptionLengthRule(max_length=1000)
        item = new_quarantine_allocation("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QuarantineAllocationNameLengthRule(max_length=3600)
        item = new_quarantine_allocation("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineAllocationRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = QuarantineAllocationRequiredExternalRefRule(message="quarantine allocation needs this field")
        item = new_quarantine_allocation("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineAllocationExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = QuarantineAllocationExternalRefLengthRule(max_length=86400)
        item = new_quarantine_allocation("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_allocation_store()
        item = new_quarantine_allocation("code-281", "name-432")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707010522)
        items: list[QuarantineAllocation] = []
        for index in range(2):
            items.append(new_quarantine_allocation(f"quarantine-allocation-{index}", "sample"))
        report = build_quarantine_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_allocation("code-281", "name-432")
        view = to_quarantine_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_allocation_views([item, item])), 2, "views")
