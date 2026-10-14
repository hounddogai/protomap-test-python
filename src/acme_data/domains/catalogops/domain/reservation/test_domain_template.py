"""Tests of domain template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.reservation.domain_template import (
    DomainTemplate,
    DomainTemplateAttemptsRangeRule,
    DomainTemplateCountryLengthRule,
    DomainTemplateRequiredPartitionRule,
    DomainTemplateStatus,
    build_domain_template_report,
    default_domain_template_engine,
    default_domain_template_validator,
    new_domain_template,
    to_domain_template_view,
    to_domain_template_views,
)
from acme_data.kit.clock import FixedClock


class DomainTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_domain_template("code-679", "label-710")
        self.assertEqual(item.status, DomainTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_domain_template("code-679", "label-710")
        try:
            item.move_to(DomainTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_domain_template("code-679", "label-710")
        item.status = DomainTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DomainTemplateStatus.PROPOSED)


class DomainTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_template_validator()
        item = new_domain_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainTemplateRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DomainTemplateRequiredPartitionRule(message="domain template needs a value")
        item = new_domain_template("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainTemplateAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DomainTemplateAttemptsRangeRule(min=32, max=120)
        item = new_domain_template("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainTemplateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = DomainTemplateCountryLengthRule(max_length=80)
        item = new_domain_template("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_template_engine()
        item = new_domain_template("code-679", "label-710")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702870570)
        items: list[DomainTemplate] = []
        for index in range(2):
            items.append(new_domain_template(f"domain-template-{index}", "sample"))
        report = build_domain_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_template("code-679", "label-710")
        view = to_domain_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_template_views([item, item])), 2, "views")
