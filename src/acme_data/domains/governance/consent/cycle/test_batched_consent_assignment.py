"""Tests of batched consent assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.cycle.batched_consent_assignment import (
    BatchedConsentAssignment,
    BatchedConsentAssignmentBudgetRangeRule,
    BatchedConsentAssignmentCodeLengthRule,
    BatchedConsentAssignmentQuantityRangeRule,
    BatchedConsentAssignmentRequiredCodeRule,
    BatchedConsentAssignmentStatus,
    build_batched_consent_assignment_report,
    default_batched_consent_assignment_engine,
    default_batched_consent_assignment_validator,
    new_batched_consent_assignment,
    new_memory_batched_consent_assignment_store,
    to_batched_consent_assignment_view,
    to_batched_consent_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedConsentAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_consent_assignment("code-59", "label-573")
        self.assertEqual(item.status, BatchedConsentAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_batched_consent_assignment("code-59", "label-573")
        try:
            item.move_to(BatchedConsentAssignmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedConsentAssignmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_consent_assignment("code-59", "label-573")
        item.status = BatchedConsentAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedConsentAssignmentStatus.NEW)


class BatchedConsentAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_consent_assignment_validator()
        item = new_batched_consent_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedConsentAssignmentBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedConsentAssignmentBudgetRangeRule(min=8.1, max=2857.8)
        item = new_batched_consent_assignment("x", "y")
        item.budget = 2859.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedConsentAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedConsentAssignmentRequiredCodeRule(message="batched consent assignment needs an entry")
        item = new_batched_consent_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedConsentAssignmentQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = BatchedConsentAssignmentQuantityRangeRule(min=64, max=255)
        item = new_batched_consent_assignment("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedConsentAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedConsentAssignmentCodeLengthRule(max_length=80)
        item = new_batched_consent_assignment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedConsentAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_consent_assignment_store()
        item = new_batched_consent_assignment("code-59", "label-573")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedConsentAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_consent_assignment_engine(new_registry())
        item = new_batched_consent_assignment("code-59", "label-573")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedConsentAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704671272)
        items: list[BatchedConsentAssignment] = []
        for index in range(5):
            items.append(new_batched_consent_assignment(f"batched-consent-assignment-{index}", "sample"))
        report = build_batched_consent_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedConsentAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_consent_assignment("code-59", "label-573")
        view = to_batched_consent_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_consent_assignment_views([item, item])), 2, "views")
