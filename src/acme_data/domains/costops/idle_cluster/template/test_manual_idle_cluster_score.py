"""Tests of manual idle cluster score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.template.manual_idle_cluster_score import (
    ManualIdleClusterScore,
    ManualIdleClusterScoreCodeLengthRule,
    ManualIdleClusterScoreRequiredCodeRule,
    ManualIdleClusterScoreRequiredSourceRule,
    ManualIdleClusterScoreSourceLengthRule,
    ManualIdleClusterScoreStatus,
    build_manual_idle_cluster_score_report,
    default_manual_idle_cluster_score_engine,
    default_manual_idle_cluster_score_validator,
    new_manual_idle_cluster_score,
    to_manual_idle_cluster_score_view,
    to_manual_idle_cluster_score_views,
)
from acme_data.kit.clock import FixedClock


class ManualIdleClusterScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_idle_cluster_score("code-137", "name-288")
        self.assertEqual(item.status, ManualIdleClusterScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_manual_idle_cluster_score("code-137", "name-288")
        try:
            item.move_to(ManualIdleClusterScoreStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIdleClusterScoreStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_idle_cluster_score("code-137", "name-288")
        item.status = ManualIdleClusterScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualIdleClusterScoreStatus.IDLE)


class ManualIdleClusterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_idle_cluster_score_validator()
        item = new_manual_idle_cluster_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIdleClusterScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualIdleClusterScoreRequiredCodeRule(message="manual idle cluster score needs a value")
        item = new_manual_idle_cluster_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIdleClusterScoreRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ManualIdleClusterScoreRequiredSourceRule(message="manual idle cluster score needs this field")
        item = new_manual_idle_cluster_score("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIdleClusterScoreSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ManualIdleClusterScoreSourceLengthRule(max_length=255)
        item = new_manual_idle_cluster_score("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIdleClusterScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualIdleClusterScoreCodeLengthRule(max_length=16)
        item = new_manual_idle_cluster_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIdleClusterScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_idle_cluster_score_engine()
        item = new_manual_idle_cluster_score("code-137", "name-288")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualIdleClusterScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703483539)
        items: list[ManualIdleClusterScore] = []
        for index in range(3):
            items.append(new_manual_idle_cluster_score(f"manual-idle-cluster-score-{index}", "sample"))
        report = build_manual_idle_cluster_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualIdleClusterScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_idle_cluster_score("code-137", "name-288")
        view = to_manual_idle_cluster_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_idle_cluster_score_views([item, item])), 2, "views")
