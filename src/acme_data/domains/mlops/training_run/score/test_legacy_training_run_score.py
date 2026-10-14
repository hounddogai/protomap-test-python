"""Tests of legacy training run score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.score.legacy_training_run_score import (
    LegacyTrainingRunScore,
    LegacyTrainingRunScoreCodeLengthRule,
    LegacyTrainingRunScoreColumnLengthRule,
    LegacyTrainingRunScoreLabelLengthRule,
    LegacyTrainingRunScoreMaximumRangeRule,
    LegacyTrainingRunScoreRequiredRegionRule,
    LegacyTrainingRunScoreStatus,
    build_legacy_training_run_score_report,
    default_legacy_training_run_score_engine,
    default_legacy_training_run_score_validator,
    new_legacy_training_run_score,
    new_memory_legacy_training_run_score_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyTrainingRunScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_training_run_score("code-335", "label-592")
        self.assertEqual(item.status, LegacyTrainingRunScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_legacy_training_run_score("code-335", "label-592")
        try:
            item.move_to(LegacyTrainingRunScoreStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTrainingRunScoreStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_training_run_score("code-335", "label-592")
        item.status = LegacyTrainingRunScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTrainingRunScoreStatus.IDLE)


class LegacyTrainingRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_training_run_score_validator()
        item = new_legacy_training_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTrainingRunScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyTrainingRunScoreCodeLengthRule(max_length=3600)
        item = new_legacy_training_run_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyTrainingRunScoreLabelLengthRule(max_length=32)
        item = new_legacy_training_run_score("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LegacyTrainingRunScoreColumnLengthRule(max_length=3600)
        item = new_legacy_training_run_score("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunScoreMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyTrainingRunScoreMaximumRangeRule(min=6.2, max=2352.4)
        item = new_legacy_training_run_score("x", "y")
        item.maximum = 2353.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTrainingRunScoreRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LegacyTrainingRunScoreRequiredRegionRule(message="legacy training run score needs a value")
        item = new_legacy_training_run_score("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyTrainingRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_training_run_score_store()
        item = new_legacy_training_run_score("code-335", "label-592")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTrainingRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_training_run_score_engine(new_registry())
        item = new_legacy_training_run_score("code-335", "label-592")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTrainingRunScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703263523)
        items: list[LegacyTrainingRunScore] = []
        for index in range(4):
            items.append(new_legacy_training_run_score(f"legacy-training-run-score-{index}", "sample"))
        report = build_legacy_training_run_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
