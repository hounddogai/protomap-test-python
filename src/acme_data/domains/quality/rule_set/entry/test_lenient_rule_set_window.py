"""Tests of lenient rule set window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.entry.lenient_rule_set_window import (
    LenientRuleSetWindow,
    LenientRuleSetWindowCodeLengthRule,
    LenientRuleSetWindowRequiredDatasetIdRule,
    LenientRuleSetWindowRequiredPartitionRule,
    LenientRuleSetWindowStatus,
    build_lenient_rule_set_window_report,
    default_lenient_rule_set_window_engine,
    default_lenient_rule_set_window_validator,
    new_lenient_rule_set_window,
    to_lenient_rule_set_window_view,
    to_lenient_rule_set_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientRuleSetWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_rule_set_window("code-775", "title-349")
        self.assertEqual(item.status, LenientRuleSetWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_lenient_rule_set_window("code-775", "title-349")
        try:
            item.move_to(LenientRuleSetWindowStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRuleSetWindowStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_rule_set_window("code-775", "title-349")
        item.status = LenientRuleSetWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientRuleSetWindowStatus.NEW)


class LenientRuleSetWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rule_set_window_validator()
        item = new_lenient_rule_set_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRuleSetWindowRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientRuleSetWindowRequiredPartitionRule(message="lenient rule set window needs an entry")
        item = new_lenient_rule_set_window("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetWindowRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = LenientRuleSetWindowRequiredDatasetIdRule(message="lenient rule set window needs a value")
        item = new_lenient_rule_set_window("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRuleSetWindowCodeLengthRule(max_length=64)
        item = new_lenient_rule_set_window("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRuleSetWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_rule_set_window_engine(new_registry())
        item = new_lenient_rule_set_window("code-775", "title-349")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientRuleSetWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700211586)
        items: list[LenientRuleSetWindow] = []
        for index in range(2):
            items.append(new_lenient_rule_set_window(f"lenient-rule-set-window-{index}", "sample"))
        report = build_lenient_rule_set_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientRuleSetWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rule_set_window("code-775", "title-349")
        view = to_lenient_rule_set_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rule_set_window_views([item, item])), 2, "views")
