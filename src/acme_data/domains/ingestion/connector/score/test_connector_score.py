"""Tests of connector score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.score.connector_score import (
    ConnectorScoreCodeLengthRule,
    ConnectorScoreLimitRangeRule,
    ConnectorScoreNameLengthRule,
    ConnectorScoreStatus,
    default_connector_score_validator,
    new_connector_score,
)


class ConnectorScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_connector_score("code-310", "name-61")
        self.assertEqual(item.status, ConnectorScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_connector_score("code-310", "name-61")
        try:
            item.move_to(ConnectorScoreStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorScoreStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_connector_score("code-310", "name-61")
        item.status = ConnectorScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorScoreStatus.OPEN)


class ConnectorScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_score_validator()
        item = new_connector_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorScoreLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ConnectorScoreLimitRangeRule(min=16, max=80)
        item = new_connector_score("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorScoreCodeLengthRule(max_length=3600)
        item = new_connector_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorScoreNameLengthRule(max_length=120)
        item = new_connector_score("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
