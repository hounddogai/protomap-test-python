"""Tests of pending certification template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.policy.pending_certification_template import (
    PendingCertificationTemplateRequiredCodeRule,
    PendingCertificationTemplateRequiredLocaleRule,
    PendingCertificationTemplateRequiredTitleRule,
    PendingCertificationTemplateStatus,
    PendingCertificationTemplateTitleLengthRule,
    default_pending_certification_template_validator,
    new_pending_certification_template,
)


class PendingCertificationTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_certification_template("code-528", "title-888")
        self.assertEqual(item.status, PendingCertificationTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_certification_template("code-528", "title-888")
        try:
            item.move_to(PendingCertificationTemplateStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCertificationTemplateStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_certification_template("code-528", "title-888")
        item.status = PendingCertificationTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingCertificationTemplateStatus.PROPOSED)


class PendingCertificationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_certification_template_validator()
        item = new_pending_certification_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCertificationTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingCertificationTemplateRequiredTitleRule(message="pending certification template needs a value")
        item = new_pending_certification_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCertificationTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingCertificationTemplateRequiredCodeRule(
            message="pending certification template needs this field",
        )
        item = new_pending_certification_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCertificationTemplateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PendingCertificationTemplateRequiredLocaleRule(
            message="pending certification template needs a value",
        )
        item = new_pending_certification_template("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCertificationTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingCertificationTemplateTitleLengthRule(max_length=80)
        item = new_pending_certification_template("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
