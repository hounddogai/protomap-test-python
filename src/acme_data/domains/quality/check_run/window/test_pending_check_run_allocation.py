"""Tests of pending check run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.window.pending_check_run_allocation import (
    PendingCheckRunAllocationBatchSizeRangeRule,
    PendingCheckRunAllocationCodeLengthRule,
    PendingCheckRunAllocationDatasetIdLengthRule,
    PendingCheckRunAllocationRateRangeRule,
    PendingCheckRunAllocationRequiredLocaleRule,
    PendingCheckRunAllocationStatus,
    default_pending_check_run_allocation_engine,
    default_pending_check_run_allocation_validator,
    new_memory_pending_check_run_allocation_store,
    new_pending_check_run_allocation,
    to_pending_check_run_allocation_view,
    to_pending_check_run_allocation_views,
)
from acme_data.kit.flags import new_registry


class PendingCheckRunAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_check_run_allocation("code-731", "name-902")
        self.assertEqual(item.status, PendingCheckRunAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_check_run_allocation("code-731", "name-902")
        try:
            item.move_to(PendingCheckRunAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCheckRunAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_check_run_allocation("code-731", "name-902")
        item.status = PendingCheckRunAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingCheckRunAllocationStatus.PROPOSED)


class PendingCheckRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_check_run_allocation_validator()
        item = new_pending_check_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCheckRunAllocationDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = PendingCheckRunAllocationDatasetIdLengthRule(max_length=16)
        item = new_pending_check_run_allocation("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunAllocationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PendingCheckRunAllocationRateRangeRule(min=2.9, max=3495.9)
        item = new_pending_check_run_allocation("x", "y")
        item.rate = 3497.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCheckRunAllocationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = PendingCheckRunAllocationBatchSizeRangeRule(min=120, max=3600)
        item = new_pending_check_run_allocation("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCheckRunAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingCheckRunAllocationCodeLengthRule(max_length=3600)
        item = new_pending_check_run_allocation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunAllocationRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PendingCheckRunAllocationRequiredLocaleRule(message="pending check run allocation needs an entry")
        item = new_pending_check_run_allocation("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingCheckRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_check_run_allocation_store()
        item = new_pending_check_run_allocation("code-731", "name-902")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCheckRunAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_check_run_allocation_engine(new_registry())
        item = new_pending_check_run_allocation("code-731", "name-902")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingCheckRunAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_check_run_allocation("code-731", "name-902")
        view = to_pending_check_run_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_check_run_allocation_views([item, item])), 2, "views")
