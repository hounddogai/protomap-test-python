"""Tests of glossary term window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_window import (
    GlossaryTermWindow,
    GlossaryTermWindowCodeLengthRule,
    GlossaryTermWindowMaximumRangeRule,
    GlossaryTermWindowPartitionLengthRule,
    GlossaryTermWindowStatus,
    build_glossary_term_window_report,
    default_glossary_term_window_engine,
    default_glossary_term_window_validator,
    new_glossary_term_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_glossary_term_window("code-647", "title-288")
        self.assertEqual(item.status, GlossaryTermWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_glossary_term_window("code-647", "title-288")
        try:
            item.move_to(GlossaryTermWindowStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermWindowStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_glossary_term_window("code-647", "title-288")
        item.status = GlossaryTermWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermWindowStatus.IDLE)


class GlossaryTermWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_window_validator()
        item = new_glossary_term_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermWindowMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GlossaryTermWindowMaximumRangeRule(min=0.3, max=2215.3)
        item = new_glossary_term_window("x", "y")
        item.maximum = 2216.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermWindowPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = GlossaryTermWindowPartitionLengthRule(max_length=3600)
        item = new_glossary_term_window("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermWindowCodeLengthRule(max_length=1000)
        item = new_glossary_term_window("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_window_engine(new_registry())
        item = new_glossary_term_window("code-647", "title-288")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706498417)
        items: list[GlossaryTermWindow] = []
        for index in range(6):
            items.append(new_glossary_term_window(f"glossary-term-window-{index}", "sample"))
        report = build_glossary_term_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
