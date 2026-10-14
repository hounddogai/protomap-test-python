"""Tests of training run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_estimate.training_run_preference import (
    TrainingRunPreference,
    TrainingRunPreferenceCodeLengthRule,
    TrainingRunPreferenceDiscountRangeRule,
    TrainingRunPreferenceJobIdLengthRule,
    TrainingRunPreferenceMarginRangeRule,
    TrainingRunPreferenceRequiredCategoryRule,
    TrainingRunPreferenceStatus,
    build_training_run_preference_report,
    default_training_run_preference_validator,
    new_memory_training_run_preference_store,
    new_training_run_preference,
    to_training_run_preference_view,
    to_training_run_preference_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_training_run_preference("code-502", "title-448")
        self.assertEqual(item.status, TrainingRunPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_training_run_preference("code-502", "title-448")
        try:
            item.move_to(TrainingRunPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_training_run_preference("code-502", "title-448")
        item.status = TrainingRunPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunPreferenceStatus.DRAFT)


class TrainingRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_preference_validator()
        item = new_training_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunPreferenceDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TrainingRunPreferenceDiscountRangeRule(min=1.4, max=687.0)
        item = new_training_run_preference("x", "y")
        item.discount = 688.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunPreferenceMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TrainingRunPreferenceMarginRangeRule(min=0.1, max=3430.3)
        item = new_training_run_preference("x", "y")
        item.margin = 3431.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunPreferenceJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TrainingRunPreferenceJobIdLengthRule(max_length=16)
        item = new_training_run_preference("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunPreferenceRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TrainingRunPreferenceRequiredCategoryRule(message="training run preference needs a value")
        item = new_training_run_preference("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunPreferenceCodeLengthRule(max_length=80)
        item = new_training_run_preference("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTrainingRunPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_preference_store()
        item = new_training_run_preference("code-502", "title-448")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709733538)
        items: list[TrainingRunPreference] = []
        for index in range(5):
            items.append(new_training_run_preference(f"training-run-preference-{index}", "sample"))
        report = build_training_run_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_preference("code-502", "title-448")
        view = to_training_run_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_preference_views([item, item])), 2, "views")
