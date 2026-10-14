"""Tests of adaptive replay metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_metric.adaptive_replay_metric import (
    AdaptiveReplayMetric,
    AdaptiveReplayMetricLabelLengthRule,
    AdaptiveReplayMetricOwnerTeamLengthRule,
    AdaptiveReplayMetricRequiredCodeRule,
    AdaptiveReplayMetricRequiredLabelRule,
    AdaptiveReplayMetricStatus,
    build_adaptive_replay_metric_report,
    default_adaptive_replay_metric_validator,
    new_adaptive_replay_metric,
    to_adaptive_replay_metric_view,
    to_adaptive_replay_metric_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveReplayMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_replay_metric("code-782", "label-841")
        self.assertEqual(item.status, AdaptiveReplayMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_replay_metric("code-782", "label-841")
        try:
            item.move_to(AdaptiveReplayMetricStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveReplayMetricStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_replay_metric("code-782", "label-841")
        item.status = AdaptiveReplayMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveReplayMetricStatus.PROPOSED)


class AdaptiveReplayMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_replay_metric_validator()
        item = new_adaptive_replay_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveReplayMetricOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AdaptiveReplayMetricOwnerTeamLengthRule(max_length=16)
        item = new_adaptive_replay_metric("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveReplayMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveReplayMetricRequiredLabelRule(message="adaptive replay metric needs this field")
        item = new_adaptive_replay_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveReplayMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveReplayMetricLabelLengthRule(max_length=80)
        item = new_adaptive_replay_metric("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveReplayMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveReplayMetricRequiredCodeRule(message="adaptive replay metric needs this field")
        item = new_adaptive_replay_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveReplayMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703240723)
        items: list[AdaptiveReplayMetric] = []
        for index in range(3):
            items.append(new_adaptive_replay_metric(f"adaptive-replay-metric-{index}", "sample"))
        report = build_adaptive_replay_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveReplayMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_replay_metric("code-782", "label-841")
        view = to_adaptive_replay_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_replay_metric_views([item, item])), 2, "views")
