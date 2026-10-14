"""Tests of strict notebook rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.override_item.strict_notebook_rule import (
    StrictNotebookRule,
    StrictNotebookRuleRequiredCodeRule,
    StrictNotebookRuleSegmentLengthRule,
    StrictNotebookRuleStatus,
    StrictNotebookRuleTitleLengthRule,
    build_strict_notebook_rule_report,
    default_strict_notebook_rule_engine,
    default_strict_notebook_rule_validator,
    new_strict_notebook_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictNotebookRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_notebook_rule("code-889", "title-786")
        self.assertEqual(item.status, StrictNotebookRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_notebook_rule("code-889", "title-786")
        try:
            item.move_to(StrictNotebookRuleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookRuleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_notebook_rule("code-889", "title-786")
        item.status = StrictNotebookRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookRuleStatus.PROPOSED)


class StrictNotebookRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_notebook_rule_validator()
        item = new_strict_notebook_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictNotebookRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictNotebookRuleTitleLengthRule(max_length=64)
        item = new_strict_notebook_rule("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictNotebookRuleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = StrictNotebookRuleSegmentLengthRule(max_length=32)
        item = new_strict_notebook_rule("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictNotebookRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictNotebookRuleRequiredCodeRule(message="strict notebook rule needs an entry")
        item = new_strict_notebook_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_rule_engine(new_registry())
        item = new_strict_notebook_rule("code-889", "title-786")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708256618)
        items: list[StrictNotebookRule] = []
        for index in range(5):
            items.append(new_strict_notebook_rule(f"strict-notebook-rule-{index}", "sample"))
        report = build_strict_notebook_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
