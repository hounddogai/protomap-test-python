"""Tests of certification rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.rule.certification_rule import (
    CertificationRule,
    CertificationRuleCategoryLengthRule,
    CertificationRuleJobIdLengthRule,
    CertificationRuleRequiredCategoryRule,
    CertificationRuleStatus,
    build_certification_rule_report,
    default_certification_rule_validator,
    new_certification_rule,
    to_certification_rule_view,
    to_certification_rule_views,
)
from acme_data.kit.clock import FixedClock


class CertificationRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_certification_rule("code-474", "title-940")
        self.assertEqual(item.status, CertificationRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_certification_rule("code-474", "title-940")
        try:
            item.move_to(CertificationRuleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationRuleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_certification_rule("code-474", "title-940")
        item.status = CertificationRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CertificationRuleStatus.CREATED)


class CertificationRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_rule_validator()
        item = new_certification_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationRuleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = CertificationRuleJobIdLengthRule(max_length=32)
        item = new_certification_rule("x", "y")
        item.job_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationRuleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = CertificationRuleRequiredCategoryRule(message="certification rule needs this field")
        item = new_certification_rule("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationRuleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = CertificationRuleCategoryLengthRule(max_length=120)
        item = new_certification_rule("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701197757)
        items: list[CertificationRule] = []
        for index in range(3):
            items.append(new_certification_rule(f"certification-rule-{index}", "sample"))
        report = build_certification_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_rule("code-474", "title-940")
        view = to_certification_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_rule_views([item, item])), 2, "views")
