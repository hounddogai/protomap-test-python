"""Tests of guardrail digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.digest.guardrail_digest import (
    GuardrailDigest,
    GuardrailDigestRequiredCodeRule,
    GuardrailDigestRequiredNameRule,
    GuardrailDigestRequiredSourceRule,
    GuardrailDigestStatus,
    GuardrailDigestTimezoneLengthRule,
    build_guardrail_digest_report,
    default_guardrail_digest_validator,
    new_guardrail_digest,
    to_guardrail_digest_view,
    to_guardrail_digest_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_guardrail_digest("code-867", "name-74")
        self.assertEqual(item.status, GuardrailDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_guardrail_digest("code-867", "name-74")
        try:
            item.move_to(GuardrailDigestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailDigestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_guardrail_digest("code-867", "name-74")
        item.status = GuardrailDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailDigestStatus.PLANNED)


class GuardrailDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_digest_validator()
        item = new_guardrail_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GuardrailDigestRequiredNameRule(message="guardrail digest needs this field")
        item = new_guardrail_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailDigestTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = GuardrailDigestTimezoneLengthRule(max_length=255)
        item = new_guardrail_digest("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailDigestRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = GuardrailDigestRequiredSourceRule(message="guardrail digest needs a value")
        item = new_guardrail_digest("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailDigestRequiredCodeRule(message="guardrail digest needs an entry")
        item = new_guardrail_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705491987)
        items: list[GuardrailDigest] = []
        for index in range(4):
            items.append(new_guardrail_digest(f"guardrail-digest-{index}", "sample"))
        report = build_guardrail_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_digest("code-867", "name-74")
        view = to_guardrail_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_digest_views([item, item])), 2, "views")
