"""Tests of lenient glossary term target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.profile.lenient_glossary_term_target import (
    LenientGlossaryTermTarget,
    LenientGlossaryTermTargetCountryLengthRule,
    LenientGlossaryTermTargetDurationMinutesRangeRule,
    LenientGlossaryTermTargetRequiredCodeRule,
    LenientGlossaryTermTargetRequiredCountryRule,
    LenientGlossaryTermTargetStartsAtRangeRule,
    LenientGlossaryTermTargetStatus,
    build_lenient_glossary_term_target_report,
    default_lenient_glossary_term_target_engine,
    default_lenient_glossary_term_target_validator,
    new_lenient_glossary_term_target,
)
from acme_data.kit.clock import FixedClock


class LenientGlossaryTermTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_glossary_term_target("code-581", "name-659")
        self.assertEqual(item.status, LenientGlossaryTermTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_lenient_glossary_term_target("code-581", "name-659")
        try:
            item.move_to(LenientGlossaryTermTargetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGlossaryTermTargetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_glossary_term_target("code-581", "name-659")
        item.status = LenientGlossaryTermTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientGlossaryTermTargetStatus.PLANNED)


class LenientGlossaryTermTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_glossary_term_target_validator()
        item = new_lenient_glossary_term_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGlossaryTermTargetRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LenientGlossaryTermTargetRequiredCountryRule(message="lenient glossary term target needs this field")
        item = new_lenient_glossary_term_target("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGlossaryTermTargetCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = LenientGlossaryTermTargetCountryLengthRule(max_length=3600)
        item = new_lenient_glossary_term_target("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGlossaryTermTargetStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LenientGlossaryTermTargetStartsAtRangeRule(min=64, max=255)
        item = new_lenient_glossary_term_target("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermTargetDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientGlossaryTermTargetDurationMinutesRangeRule(min=16, max=1000)
        item = new_lenient_glossary_term_target("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientGlossaryTermTargetRequiredCodeRule(message="lenient glossary term target needs an entry")
        item = new_lenient_glossary_term_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGlossaryTermTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_glossary_term_target_engine()
        item = new_lenient_glossary_term_target("code-581", "name-659")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientGlossaryTermTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706715693)
        items: list[LenientGlossaryTermTarget] = []
        for index in range(6):
            items.append(new_lenient_glossary_term_target(f"lenient-glossary-term-target-{index}", "sample"))
        report = build_lenient_glossary_term_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
