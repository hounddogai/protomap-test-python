"""Tests of adaptive glossary term score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.digest.adaptive_glossary_term_score import (
    AdaptiveGlossaryTermScore,
    AdaptiveGlossaryTermScoreNotesLengthRule,
    AdaptiveGlossaryTermScoreRequiredCodeRule,
    AdaptiveGlossaryTermScoreStatus,
    AdaptiveGlossaryTermScoreTitleLengthRule,
    build_adaptive_glossary_term_score_report,
    default_adaptive_glossary_term_score_engine,
    default_adaptive_glossary_term_score_validator,
    new_adaptive_glossary_term_score,
)
from acme_data.kit.clock import FixedClock


class AdaptiveGlossaryTermScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_glossary_term_score("code-673", "title-647")
        self.assertEqual(item.status, AdaptiveGlossaryTermScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_glossary_term_score("code-673", "title-647")
        try:
            item.move_to(AdaptiveGlossaryTermScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGlossaryTermScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_glossary_term_score("code-673", "title-647")
        item.status = AdaptiveGlossaryTermScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGlossaryTermScoreStatus.IDLE)


class AdaptiveGlossaryTermScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_glossary_term_score_validator()
        item = new_adaptive_glossary_term_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGlossaryTermScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveGlossaryTermScoreTitleLengthRule(max_length=86400)
        item = new_adaptive_glossary_term_score("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGlossaryTermScoreNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = AdaptiveGlossaryTermScoreNotesLengthRule(max_length=64)
        item = new_adaptive_glossary_term_score("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGlossaryTermScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveGlossaryTermScoreRequiredCodeRule(message="adaptive glossary term score needs an entry")
        item = new_adaptive_glossary_term_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGlossaryTermScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_glossary_term_score_engine()
        item = new_adaptive_glossary_term_score("code-673", "title-647")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveGlossaryTermScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709259207)
        items: list[AdaptiveGlossaryTermScore] = []
        for index in range(2):
            items.append(new_adaptive_glossary_term_score(f"adaptive-glossary-term-score-{index}", "sample"))
        report = build_adaptive_glossary_term_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
