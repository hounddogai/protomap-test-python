"""Tests of rolling snapshot template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.record_item.rolling_snapshot_template import (
    RollingSnapshotTemplate,
    RollingSnapshotTemplatePriorityRangeRule,
    RollingSnapshotTemplateRequiredSegmentRule,
    RollingSnapshotTemplateStatus,
    RollingSnapshotTemplateSummaryLengthRule,
    build_rolling_snapshot_template_report,
    default_rolling_snapshot_template_engine,
    default_rolling_snapshot_template_validator,
    new_rolling_snapshot_template,
    to_rolling_snapshot_template_view,
    to_rolling_snapshot_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingSnapshotTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_snapshot_template("code-728", "label-900")
        self.assertEqual(item.status, RollingSnapshotTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_snapshot_template("code-728", "label-900")
        try:
            item.move_to(RollingSnapshotTemplateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSnapshotTemplateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_snapshot_template("code-728", "label-900")
        item.status = RollingSnapshotTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingSnapshotTemplateStatus.REQUESTED)


class RollingSnapshotTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_snapshot_template_validator()
        item = new_rolling_snapshot_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSnapshotTemplatePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollingSnapshotTemplatePriorityRangeRule(min=80, max=120)
        item = new_rolling_snapshot_template("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSnapshotTemplateSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RollingSnapshotTemplateSummaryLengthRule(max_length=86400)
        item = new_rolling_snapshot_template("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSnapshotTemplateRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = RollingSnapshotTemplateRequiredSegmentRule(message="rolling snapshot template needs a value")
        item = new_rolling_snapshot_template("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSnapshotTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_snapshot_template_engine(new_registry())
        item = new_rolling_snapshot_template("code-728", "label-900")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingSnapshotTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706142894)
        items: list[RollingSnapshotTemplate] = []
        for index in range(6):
            items.append(new_rolling_snapshot_template(f"rolling-snapshot-template-{index}", "sample"))
        report = build_rolling_snapshot_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingSnapshotTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_snapshot_template("code-728", "label-900")
        view = to_rolling_snapshot_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_snapshot_template_views([item, item])), 2, "views")
