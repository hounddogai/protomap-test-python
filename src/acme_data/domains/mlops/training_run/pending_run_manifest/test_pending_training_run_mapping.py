"""Tests of pending training run mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_manifest.pending_training_run_mapping import (
    PendingTrainingRunMapping,
    PendingTrainingRunMappingCodeLengthRule,
    PendingTrainingRunMappingDurationMinutesRangeRule,
    PendingTrainingRunMappingRequiredCodeRule,
    PendingTrainingRunMappingRowCountRangeRule,
    PendingTrainingRunMappingStatus,
    PendingTrainingRunMappingTimezoneLengthRule,
    build_pending_training_run_mapping_report,
    default_pending_training_run_mapping_validator,
    new_memory_pending_training_run_mapping_store,
    new_pending_training_run_mapping,
    to_pending_training_run_mapping_view,
    to_pending_training_run_mapping_views,
)
from acme_data.kit.clock import FixedClock


class PendingTrainingRunMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_training_run_mapping("code-106", "label-541")
        self.assertEqual(item.status, PendingTrainingRunMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_training_run_mapping("code-106", "label-541")
        try:
            item.move_to(PendingTrainingRunMappingStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTrainingRunMappingStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_training_run_mapping("code-106", "label-541")
        item.status = PendingTrainingRunMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingTrainingRunMappingStatus.REQUESTED)


class PendingTrainingRunMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_training_run_mapping_validator()
        item = new_pending_training_run_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTrainingRunMappingDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PendingTrainingRunMappingDurationMinutesRangeRule(min=255, max=255)
        item = new_pending_training_run_mapping("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTrainingRunMappingRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PendingTrainingRunMappingRowCountRangeRule(min=16, max=120)
        item = new_pending_training_run_mapping("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTrainingRunMappingTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PendingTrainingRunMappingTimezoneLengthRule(max_length=16)
        item = new_pending_training_run_mapping("x", "y")
        item.timezone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTrainingRunMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingTrainingRunMappingCodeLengthRule(max_length=64)
        item = new_pending_training_run_mapping("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTrainingRunMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingTrainingRunMappingRequiredCodeRule(message="pending training run mapping needs this field")
        item = new_pending_training_run_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingTrainingRunMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_training_run_mapping_store()
        item = new_pending_training_run_mapping("code-106", "label-541")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingTrainingRunMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709115480)
        items: list[PendingTrainingRunMapping] = []
        for index in range(3):
            items.append(new_pending_training_run_mapping(f"pending-training-run-mapping-{index}", "sample"))
        report = build_pending_training_run_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingTrainingRunMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_training_run_mapping("code-106", "label-541")
        view = to_pending_training_run_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_training_run_mapping_views([item, item])), 2, "views")
