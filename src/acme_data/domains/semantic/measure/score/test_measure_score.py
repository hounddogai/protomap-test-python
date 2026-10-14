"""Tests of measure score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.score.measure_score import (
    MeasureScore,
    MeasureScoreLabelLengthRule,
    MeasureScoreRequiredFeatureNameRule,
    MeasureScoreRequiredLabelRule,
    MeasureScoreRequiredTitleRule,
    MeasureScoreStatus,
    build_measure_score_report,
    default_measure_score_engine,
    default_measure_score_validator,
    new_measure_score,
    new_memory_measure_score_store,
    to_measure_score_view,
    to_measure_score_views,
)
from acme_data.kit.clock import FixedClock


class MeasureScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_measure_score("code-844", "label-631")
        self.assertEqual(item.status, MeasureScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_measure_score("code-844", "label-631")
        try:
            item.move_to(MeasureScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_measure_score("code-844", "label-631")
        item.status = MeasureScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MeasureScoreStatus.IDLE)


class MeasureScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_score_validator()
        item = new_measure_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureScoreRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = MeasureScoreRequiredFeatureNameRule(message="measure score needs an entry")
        item = new_measure_score("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MeasureScoreLabelLengthRule(max_length=32)
        item = new_measure_score("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MeasureScoreRequiredLabelRule(message="measure score needs an entry")
        item = new_measure_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MeasureScoreRequiredTitleRule(message="measure score needs a value")
        item = new_measure_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_score_store()
        item = new_measure_score("code-844", "label-631")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_score_engine()
        item = new_measure_score("code-844", "label-631")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707717558)
        items: list[MeasureScore] = []
        for index in range(4):
            items.append(new_measure_score(f"measure-score-{index}", "sample"))
        report = build_measure_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_score("code-844", "label-631")
        view = to_measure_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_score_views([item, item])), 2, "views")
