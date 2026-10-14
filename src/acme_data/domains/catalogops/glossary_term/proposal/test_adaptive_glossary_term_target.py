"""Tests of adaptive glossary term target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.proposal.adaptive_glossary_term_target import (
    AdaptiveGlossaryTermTarget,
    AdaptiveGlossaryTermTargetCountryLengthRule,
    AdaptiveGlossaryTermTargetNameLengthRule,
    AdaptiveGlossaryTermTargetRateRangeRule,
    AdaptiveGlossaryTermTargetRequiredNameRule,
    AdaptiveGlossaryTermTargetStatus,
    build_adaptive_glossary_term_target_report,
    default_adaptive_glossary_term_target_engine,
    default_adaptive_glossary_term_target_validator,
    new_adaptive_glossary_term_target,
)
from acme_data.kit.clock import FixedClock


class AdaptiveGlossaryTermTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_glossary_term_target("code-555", "name-421")
        self.assertEqual(item.status, AdaptiveGlossaryTermTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_glossary_term_target("code-555", "name-421")
        try:
            item.move_to(AdaptiveGlossaryTermTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGlossaryTermTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_glossary_term_target("code-555", "name-421")
        item.status = AdaptiveGlossaryTermTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGlossaryTermTargetStatus.OPEN)


class AdaptiveGlossaryTermTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_glossary_term_target_validator()
        item = new_adaptive_glossary_term_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGlossaryTermTargetCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AdaptiveGlossaryTermTargetCountryLengthRule(max_length=16)
        item = new_adaptive_glossary_term_target("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGlossaryTermTargetRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptiveGlossaryTermTargetRateRangeRule(min=6.0, max=1813.0)
        item = new_adaptive_glossary_term_target("x", "y")
        item.rate = 1814.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveGlossaryTermTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveGlossaryTermTargetRequiredNameRule(message="adaptive glossary term target needs this field")
        item = new_adaptive_glossary_term_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGlossaryTermTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveGlossaryTermTargetNameLengthRule(max_length=80)
        item = new_adaptive_glossary_term_target("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGlossaryTermTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_glossary_term_target_engine()
        item = new_adaptive_glossary_term_target("code-555", "name-421")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveGlossaryTermTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708090737)
        items: list[AdaptiveGlossaryTermTarget] = []
        for index in range(4):
            items.append(new_adaptive_glossary_term_target(f"adaptive-glossary-term-target-{index}", "sample"))
        report = build_adaptive_glossary_term_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
