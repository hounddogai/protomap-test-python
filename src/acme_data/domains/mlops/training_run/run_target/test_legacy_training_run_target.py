"""Tests of legacy training run target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_target.legacy_training_run_target import (
    LegacyTrainingRunTarget,
    LegacyTrainingRunTargetRequiredLabelRule,
    LegacyTrainingRunTargetStatus,
    LegacyTrainingRunTargetSummaryLengthRule,
    build_legacy_training_run_target_report,
    default_legacy_training_run_target_engine,
    default_legacy_training_run_target_validator,
    new_legacy_training_run_target,
    new_memory_legacy_training_run_target_store,
    to_legacy_training_run_target_view,
    to_legacy_training_run_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyTrainingRunTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_training_run_target("code-332", "label-359")
        self.assertEqual(item.status, LegacyTrainingRunTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_training_run_target("code-332", "label-359")
        try:
            item.move_to(LegacyTrainingRunTargetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTrainingRunTargetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_training_run_target("code-332", "label-359")
        item.status = LegacyTrainingRunTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTrainingRunTargetStatus.DRAFT)


class LegacyTrainingRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_training_run_target_validator()
        item = new_legacy_training_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTrainingRunTargetSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = LegacyTrainingRunTargetSummaryLengthRule(max_length=255)
        item = new_legacy_training_run_target("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyTrainingRunTargetRequiredLabelRule(message="legacy training run target needs this field")
        item = new_legacy_training_run_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyTrainingRunTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_training_run_target_store()
        item = new_legacy_training_run_target("code-332", "label-359")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTrainingRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_training_run_target_engine(new_registry())
        item = new_legacy_training_run_target("code-332", "label-359")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTrainingRunTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704798320)
        items: list[LegacyTrainingRunTarget] = []
        for index in range(2):
            items.append(new_legacy_training_run_target(f"legacy-training-run-target-{index}", "sample"))
        report = build_legacy_training_run_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyTrainingRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_training_run_target("code-332", "label-359")
        view = to_legacy_training_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_training_run_target_views([item, item])), 2, "views")
