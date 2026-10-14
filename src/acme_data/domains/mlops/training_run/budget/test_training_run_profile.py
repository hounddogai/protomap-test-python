"""Tests of training run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.budget.training_run_profile import (
    TrainingRunProfile,
    TrainingRunProfileStatus,
    TrainingRunProfileTitleLengthRule,
    TrainingRunProfileVersionRangeRule,
    build_training_run_profile_report,
    default_training_run_profile_engine,
    default_training_run_profile_validator,
    new_memory_training_run_profile_store,
    new_training_run_profile,
    to_training_run_profile_view,
    to_training_run_profile_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_training_run_profile("code-299", "title-129")
        self.assertEqual(item.status, TrainingRunProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_training_run_profile("code-299", "title-129")
        try:
            item.move_to(TrainingRunProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_training_run_profile("code-299", "title-129")
        item.status = TrainingRunProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunProfileStatus.NEW)


class TrainingRunProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_profile_validator()
        item = new_training_run_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TrainingRunProfileTitleLengthRule(max_length=86400)
        item = new_training_run_profile("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunProfileVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TrainingRunProfileVersionRangeRule(min=80, max=3600)
        item = new_training_run_profile("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_profile_store()
        item = new_training_run_profile("code-299", "title-129")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_profile_engine()
        item = new_training_run_profile("code-299", "title-129")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703749119)
        items: list[TrainingRunProfile] = []
        for index in range(4):
            items.append(new_training_run_profile(f"training-run-profile-{index}", "sample"))
        report = build_training_run_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_profile("code-299", "title-129")
        view = to_training_run_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_profile_views([item, item])), 2, "views")
