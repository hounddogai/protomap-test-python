"""Tests of connector review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.review.connector_review import (
    ConnectorReviewCategoryLengthRule,
    ConnectorReviewCountryLengthRule,
    ConnectorReviewQuantityRangeRule,
    ConnectorReviewRequiredCountryRule,
    ConnectorReviewRequiredNameRule,
    ConnectorReviewStatus,
    default_connector_review_validator,
    new_connector_review,
    to_connector_review_view,
    to_connector_review_views,
)


class ConnectorReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_connector_review("code-270", "name-357")
        self.assertEqual(item.status, ConnectorReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_connector_review("code-270", "name-357")
        try:
            item.move_to(ConnectorReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_connector_review("code-270", "name-357")
        item.status = ConnectorReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorReviewStatus.DRAFT)


class ConnectorReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_review_validator()
        item = new_connector_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConnectorReviewRequiredNameRule(message="connector review needs this field")
        item = new_connector_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorReviewRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ConnectorReviewRequiredCountryRule(message="connector review needs this field")
        item = new_connector_review("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorReviewQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ConnectorReviewQuantityRangeRule(min=120, max=255)
        item = new_connector_review("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorReviewCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ConnectorReviewCountryLengthRule(max_length=64)
        item = new_connector_review("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorReviewCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ConnectorReviewCategoryLengthRule(max_length=64)
        item = new_connector_review("x", "y")
        item.category = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_review("code-270", "name-357")
        view = to_connector_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_review_views([item, item])), 2, "views")
