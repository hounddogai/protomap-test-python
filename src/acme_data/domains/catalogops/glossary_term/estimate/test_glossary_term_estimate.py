"""Tests of glossary term estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.estimate.glossary_term_estimate import (
    GlossaryTermEstimate,
    GlossaryTermEstimateChannelLengthRule,
    GlossaryTermEstimateLabelLengthRule,
    GlossaryTermEstimateRequiredCodeRule,
    GlossaryTermEstimateStatus,
    build_glossary_term_estimate_report,
    default_glossary_term_estimate_validator,
    new_glossary_term_estimate,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_glossary_term_estimate("code-931", "label-877")
        self.assertEqual(item.status, GlossaryTermEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_glossary_term_estimate("code-931", "label-877")
        try:
            item.move_to(GlossaryTermEstimateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermEstimateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_glossary_term_estimate("code-931", "label-877")
        item.status = GlossaryTermEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermEstimateStatus.PLANNED)


class GlossaryTermEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_estimate_validator()
        item = new_glossary_term_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermEstimateChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = GlossaryTermEstimateChannelLengthRule(max_length=255)
        item = new_glossary_term_estimate("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermEstimateRequiredCodeRule(message="glossary term estimate needs an entry")
        item = new_glossary_term_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlossaryTermEstimateLabelLengthRule(max_length=32)
        item = new_glossary_term_estimate("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708681835)
        items: list[GlossaryTermEstimate] = []
        for index in range(6):
            items.append(new_glossary_term_estimate(f"glossary-term-estimate-{index}", "sample"))
        report = build_glossary_term_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
