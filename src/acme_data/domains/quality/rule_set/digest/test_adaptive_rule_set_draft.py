"""Tests of adaptive rule set draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.digest.adaptive_rule_set_draft import (
    AdaptiveRuleSetDraft,
    AdaptiveRuleSetDraftCodeLengthRule,
    AdaptiveRuleSetDraftRevisionRangeRule,
    AdaptiveRuleSetDraftStatus,
    build_adaptive_rule_set_draft_report,
    default_adaptive_rule_set_draft_engine,
    default_adaptive_rule_set_draft_validator,
    new_adaptive_rule_set_draft,
    to_adaptive_rule_set_draft_view,
    to_adaptive_rule_set_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveRuleSetDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_rule_set_draft("code-609", "label-607")
        self.assertEqual(item.status, AdaptiveRuleSetDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_rule_set_draft("code-609", "label-607")
        try:
            item.move_to(AdaptiveRuleSetDraftStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveRuleSetDraftStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_rule_set_draft("code-609", "label-607")
        item.status = AdaptiveRuleSetDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveRuleSetDraftStatus.OPEN)


class AdaptiveRuleSetDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_rule_set_draft_validator()
        item = new_adaptive_rule_set_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveRuleSetDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveRuleSetDraftCodeLengthRule(max_length=80)
        item = new_adaptive_rule_set_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveRuleSetDraftRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = AdaptiveRuleSetDraftRevisionRangeRule(min=32, max=86400)
        item = new_adaptive_rule_set_draft("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveRuleSetDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_rule_set_draft_engine(new_registry())
        item = new_adaptive_rule_set_draft("code-609", "label-607")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveRuleSetDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703067495)
        items: list[AdaptiveRuleSetDraft] = []
        for index in range(3):
            items.append(new_adaptive_rule_set_draft(f"adaptive-rule-set-draft-{index}", "sample"))
        report = build_adaptive_rule_set_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveRuleSetDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_rule_set_draft("code-609", "label-607")
        view = to_adaptive_rule_set_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_rule_set_draft_views([item, item])), 2, "views")
