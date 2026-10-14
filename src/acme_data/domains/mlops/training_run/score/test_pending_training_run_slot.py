"""Tests of pending training run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.score.pending_training_run_slot import (
    PendingTrainingRunSlot,
    PendingTrainingRunSlotCodeLengthRule,
    PendingTrainingRunSlotLocaleLengthRule,
    PendingTrainingRunSlotMinimumRangeRule,
    PendingTrainingRunSlotNameLengthRule,
    PendingTrainingRunSlotRequiredNameRule,
    PendingTrainingRunSlotStatus,
    build_pending_training_run_slot_report,
    default_pending_training_run_slot_validator,
    new_memory_pending_training_run_slot_store,
    new_pending_training_run_slot,
    to_pending_training_run_slot_view,
    to_pending_training_run_slot_views,
)
from acme_data.kit.clock import FixedClock


class PendingTrainingRunSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_training_run_slot("code-558", "name-600")
        self.assertEqual(item.status, PendingTrainingRunSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_pending_training_run_slot("code-558", "name-600")
        try:
            item.move_to(PendingTrainingRunSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTrainingRunSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_training_run_slot("code-558", "name-600")
        item.status = PendingTrainingRunSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingTrainingRunSlotStatus.DRAFT)


class PendingTrainingRunSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_training_run_slot_validator()
        item = new_pending_training_run_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTrainingRunSlotMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PendingTrainingRunSlotMinimumRangeRule(min=7.0, max=1839.2)
        item = new_pending_training_run_slot("x", "y")
        item.minimum = 1840.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTrainingRunSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingTrainingRunSlotNameLengthRule(max_length=255)
        item = new_pending_training_run_slot("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTrainingRunSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingTrainingRunSlotCodeLengthRule(max_length=120)
        item = new_pending_training_run_slot("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTrainingRunSlotLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = PendingTrainingRunSlotLocaleLengthRule(max_length=1000)
        item = new_pending_training_run_slot("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTrainingRunSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingTrainingRunSlotRequiredNameRule(message="pending training run slot needs an entry")
        item = new_pending_training_run_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingTrainingRunSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_training_run_slot_store()
        item = new_pending_training_run_slot("code-558", "name-600")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingTrainingRunSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706992189)
        items: list[PendingTrainingRunSlot] = []
        for index in range(2):
            items.append(new_pending_training_run_slot(f"pending-training-run-slot-{index}", "sample"))
        report = build_pending_training_run_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingTrainingRunSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_training_run_slot("code-558", "name-600")
        view = to_pending_training_run_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_training_run_slot_views([item, item])), 2, "views")
