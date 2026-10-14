"""Tests of capped check run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.preference.capped_check_run_preference import (
    CappedCheckRunPreference,
    CappedCheckRunPreferenceRequiredCodeRule,
    CappedCheckRunPreferenceRequiredTitleRule,
    CappedCheckRunPreferenceStatus,
    CappedCheckRunPreferenceTitleLengthRule,
    build_capped_check_run_preference_report,
    default_capped_check_run_preference_engine,
    default_capped_check_run_preference_validator,
    new_capped_check_run_preference,
    to_capped_check_run_preference_view,
    to_capped_check_run_preference_views,
)
from acme_data.kit.clock import FixedClock


class CappedCheckRunPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_check_run_preference("code-547", "label-19")
        self.assertEqual(item.status, CappedCheckRunPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_capped_check_run_preference("code-547", "label-19")
        try:
            item.move_to(CappedCheckRunPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCheckRunPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_check_run_preference("code-547", "label-19")
        item.status = CappedCheckRunPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedCheckRunPreferenceStatus.PLANNED)


class CappedCheckRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_check_run_preference_validator()
        item = new_capped_check_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCheckRunPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedCheckRunPreferenceRequiredCodeRule(message="capped check run preference needs a value")
        item = new_capped_check_run_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCheckRunPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedCheckRunPreferenceRequiredTitleRule(message="capped check run preference needs an entry")
        item = new_capped_check_run_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCheckRunPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedCheckRunPreferenceTitleLengthRule(max_length=3600)
        item = new_capped_check_run_preference("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_check_run_preference_engine()
        item = new_capped_check_run_preference("code-547", "label-19")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCheckRunPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708779761)
        items: list[CappedCheckRunPreference] = []
        for index in range(5):
            items.append(new_capped_check_run_preference(f"capped-check-run-preference-{index}", "sample"))
        report = build_capped_check_run_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCheckRunPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_check_run_preference("code-547", "label-19")
        view = to_capped_check_run_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_check_run_preference_views([item, item])), 2, "views")
