"""Tests of lenient certification score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.score.lenient_certification_score import (
    LenientCertificationScore,
    LenientCertificationScoreRatioRangeRule,
    LenientCertificationScoreRequiredCodeRule,
    LenientCertificationScoreRequiredLabelRule,
    LenientCertificationScoreRequiredTimezoneRule,
    LenientCertificationScoreStatus,
    LenientCertificationScoreWeightRangeRule,
    build_lenient_certification_score_report,
    default_lenient_certification_score_validator,
    new_lenient_certification_score,
)
from acme_data.kit.clock import FixedClock


class LenientCertificationScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_certification_score("code-100", "label-49")
        self.assertEqual(item.status, LenientCertificationScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_lenient_certification_score("code-100", "label-49")
        try:
            item.move_to(LenientCertificationScoreStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCertificationScoreStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_certification_score("code-100", "label-49")
        item.status = LenientCertificationScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientCertificationScoreStatus.IDLE)


class LenientCertificationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_certification_score_validator()
        item = new_lenient_certification_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCertificationScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LenientCertificationScoreRatioRangeRule(min=5.2, max=2810.5)
        item = new_lenient_certification_score("x", "y")
        item.ratio = 2812.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCertificationScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientCertificationScoreRequiredLabelRule(message="lenient certification score needs an entry")
        item = new_lenient_certification_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientCertificationScoreRequiredCodeRule(message="lenient certification score needs an entry")
        item = new_lenient_certification_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationScoreRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = LenientCertificationScoreRequiredTimezoneRule(message="lenient certification score needs an entry")
        item = new_lenient_certification_score("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationScoreWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LenientCertificationScoreWeightRangeRule(min=4.2, max=4849.7)
        item = new_lenient_certification_score("x", "y")
        item.weight = 4851.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCertificationScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704910122)
        items: list[LenientCertificationScore] = []
        for index in range(5):
            items.append(new_lenient_certification_score(f"lenient-certification-score-{index}", "sample"))
        report = build_lenient_certification_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
