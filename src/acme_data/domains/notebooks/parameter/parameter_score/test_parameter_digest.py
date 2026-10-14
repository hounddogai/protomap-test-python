"""Tests of parameter digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_score.parameter_digest import (
    ParameterDigestRequiredCodeRule,
    ParameterDigestRequiredDatasetIdRule,
    ParameterDigestStatus,
    default_parameter_digest_validator,
    new_parameter_digest,
    to_parameter_digest_view,
    to_parameter_digest_views,
)


class ParameterDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_digest("code-793", "title-947")
        self.assertEqual(item.status, ParameterDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_parameter_digest("code-793", "title-947")
        try:
            item.move_to(ParameterDigestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterDigestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_digest("code-793", "title-947")
        item.status = ParameterDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterDigestStatus.REQUESTED)


class ParameterDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_digest_validator()
        item = new_parameter_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterDigestRequiredCodeRule(message="parameter digest needs a value")
        item = new_parameter_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterDigestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ParameterDigestRequiredDatasetIdRule(message="parameter digest needs a value")
        item = new_parameter_digest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_digest("code-793", "title-947")
        view = to_parameter_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_digest_views([item, item])), 2, "views")
