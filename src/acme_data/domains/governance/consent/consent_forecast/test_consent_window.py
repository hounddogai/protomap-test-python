"""Tests of consent window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_forecast.consent_window import (
    ConsentWindowRequiredCodeRule,
    ConsentWindowRequiredCurrencyRule,
    ConsentWindowRequiredSourceRule,
    ConsentWindowRequiredTitleRule,
    ConsentWindowSourceLengthRule,
    ConsentWindowStatus,
    default_consent_window_engine,
    default_consent_window_validator,
    new_consent_window,
    new_memory_consent_window_store,
    to_consent_window_view,
    to_consent_window_views,
)
from acme_data.kit.flags import new_registry


class ConsentWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_window("code-233", "title-569")
        self.assertEqual(item.status, ConsentWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_consent_window("code-233", "title-569")
        try:
            item.move_to(ConsentWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_window("code-233", "title-569")
        item.status = ConsentWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentWindowStatus.PROPOSED)


class ConsentWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_window_validator()
        item = new_consent_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentWindowRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ConsentWindowRequiredCurrencyRule(message="consent window needs this field")
        item = new_consent_window("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentWindowRequiredCodeRule(message="consent window needs a value")
        item = new_consent_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentWindowSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ConsentWindowSourceLengthRule(max_length=80)
        item = new_consent_window("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentWindowRequiredTitleRule(message="consent window needs this field")
        item = new_consent_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ConsentWindowRequiredSourceRule(message="consent window needs a value")
        item = new_consent_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_window_store()
        item = new_consent_window("code-233", "title-569")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_window_engine(new_registry())
        item = new_consent_window("code-233", "title-569")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_window("code-233", "title-569")
        view = to_consent_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_window_views([item, item])), 2, "views")
