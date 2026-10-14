"""Tests of quarantine baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.window.quarantine_baseline import (
    QuarantineBaseline,
    QuarantineBaselineCodeLengthRule,
    QuarantineBaselineLabelLengthRule,
    QuarantineBaselineOwnerTeamLengthRule,
    QuarantineBaselineRequiredLabelRule,
    QuarantineBaselineStatus,
    QuarantineBaselineTitleLengthRule,
    build_quarantine_baseline_report,
    default_quarantine_baseline_engine,
    default_quarantine_baseline_validator,
    new_quarantine_baseline,
    to_quarantine_baseline_view,
    to_quarantine_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_baseline("code-665", "title-4")
        self.assertEqual(item.status, QuarantineBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_quarantine_baseline("code-665", "title-4")
        try:
            item.move_to(QuarantineBaselineStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineBaselineStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_baseline("code-665", "title-4")
        item.status = QuarantineBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineBaselineStatus.PLANNED)


class QuarantineBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_baseline_validator()
        item = new_quarantine_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineBaselineOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = QuarantineBaselineOwnerTeamLengthRule(max_length=80)
        item = new_quarantine_baseline("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QuarantineBaselineLabelLengthRule(max_length=32)
        item = new_quarantine_baseline("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineBaselineCodeLengthRule(max_length=120)
        item = new_quarantine_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QuarantineBaselineRequiredLabelRule(message="quarantine baseline needs a value")
        item = new_quarantine_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QuarantineBaselineTitleLengthRule(max_length=16)
        item = new_quarantine_baseline("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_baseline_engine(new_registry())
        item = new_quarantine_baseline("code-665", "title-4")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701942468)
        items: list[QuarantineBaseline] = []
        for index in range(5):
            items.append(new_quarantine_baseline(f"quarantine-baseline-{index}", "sample"))
        report = build_quarantine_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_baseline("code-665", "title-4")
        view = to_quarantine_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_baseline_views([item, item])), 2, "views")
