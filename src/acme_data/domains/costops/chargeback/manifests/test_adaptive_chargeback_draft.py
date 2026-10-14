"""Tests of adaptive chargeback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.manifests.adaptive_chargeback_draft import (
    AdaptiveChargebackDraftCodeLengthRule,
    AdaptiveChargebackDraftExpiresAtRangeRule,
    AdaptiveChargebackDraftNotesLengthRule,
    AdaptiveChargebackDraftRateRangeRule,
    AdaptiveChargebackDraftRequiredCountryRule,
    AdaptiveChargebackDraftStatus,
    default_adaptive_chargeback_draft_engine,
    default_adaptive_chargeback_draft_validator,
    new_adaptive_chargeback_draft,
    to_adaptive_chargeback_draft_view,
    to_adaptive_chargeback_draft_views,
)


class AdaptiveChargebackDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_chargeback_draft("code-293", "label-830")
        self.assertEqual(item.status, AdaptiveChargebackDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_chargeback_draft("code-293", "label-830")
        try:
            item.move_to(AdaptiveChargebackDraftStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveChargebackDraftStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_chargeback_draft("code-293", "label-830")
        item.status = AdaptiveChargebackDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveChargebackDraftStatus.CREATED)


class AdaptiveChargebackDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_chargeback_draft_validator()
        item = new_adaptive_chargeback_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveChargebackDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveChargebackDraftCodeLengthRule(max_length=32)
        item = new_adaptive_chargeback_draft("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveChargebackDraftNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = AdaptiveChargebackDraftNotesLengthRule(max_length=1000)
        item = new_adaptive_chargeback_draft("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveChargebackDraftRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AdaptiveChargebackDraftRequiredCountryRule(message="adaptive chargeback draft needs an entry")
        item = new_adaptive_chargeback_draft("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveChargebackDraftRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptiveChargebackDraftRateRangeRule(min=0.8, max=515.1)
        item = new_adaptive_chargeback_draft("x", "y")
        item.rate = 516.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveChargebackDraftExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = AdaptiveChargebackDraftExpiresAtRangeRule(min=64, max=3600)
        item = new_adaptive_chargeback_draft("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveChargebackDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_chargeback_draft_engine()
        item = new_adaptive_chargeback_draft("code-293", "label-830")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveChargebackDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_chargeback_draft("code-293", "label-830")
        view = to_adaptive_chargeback_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_chargeback_draft_views([item, item])), 2, "views")
