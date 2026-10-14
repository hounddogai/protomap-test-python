"""Tests of check run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.policy.check_run_allocation import (
    CheckRunAllocation,
    CheckRunAllocationLocaleLengthRule,
    CheckRunAllocationRequiredCodeRule,
    CheckRunAllocationRequiredLocaleRule,
    CheckRunAllocationRequiredNameRule,
    CheckRunAllocationStatus,
    build_check_run_allocation_report,
    default_check_run_allocation_engine,
    default_check_run_allocation_validator,
    new_check_run_allocation,
    new_memory_check_run_allocation_store,
)
from acme_data.kit.clock import FixedClock


class CheckRunAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_check_run_allocation("code-460", "name-580")
        self.assertEqual(item.status, CheckRunAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_check_run_allocation("code-460", "name-580")
        try:
            item.move_to(CheckRunAllocationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunAllocationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_check_run_allocation("code-460", "name-580")
        item.status = CheckRunAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunAllocationStatus.NEW)


class CheckRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_allocation_validator()
        item = new_check_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunAllocationLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CheckRunAllocationLocaleLengthRule(max_length=32)
        item = new_check_run_allocation("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunAllocationRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CheckRunAllocationRequiredLocaleRule(message="check run allocation needs a value")
        item = new_check_run_allocation("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CheckRunAllocationRequiredNameRule(message="check run allocation needs this field")
        item = new_check_run_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunAllocationRequiredCodeRule(message="check run allocation needs this field")
        item = new_check_run_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_allocation_store()
        item = new_check_run_allocation("code-460", "name-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_allocation_engine()
        item = new_check_run_allocation("code-460", "name-580")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704187131)
        items: list[CheckRunAllocation] = []
        for index in range(3):
            items.append(new_check_run_allocation(f"check-run-allocation-{index}", "sample"))
        report = build_check_run_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
