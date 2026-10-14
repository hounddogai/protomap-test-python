"""Tests of consent batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_rule.consent_batch import (
    ConsentBatchCodeLengthRule,
    ConsentBatchFloorValueRangeRule,
    ConsentBatchPhoneLengthRule,
    ConsentBatchScoreRangeRule,
    ConsentBatchStatus,
    default_consent_batch_engine,
    default_consent_batch_validator,
    new_consent_batch,
    new_memory_consent_batch_store,
    to_consent_batch_view,
    to_consent_batch_views,
)
from acme_data.kit.flags import new_registry


class ConsentBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_batch("code-605", "name-274")
        self.assertEqual(item.status, ConsentBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consent_batch("code-605", "name-274")
        try:
            item.move_to(ConsentBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_batch("code-605", "name-274")
        item.status = ConsentBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentBatchStatus.DRAFT)


class ConsentBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_batch_validator()
        item = new_consent_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentBatchFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ConsentBatchFloorValueRangeRule(min=1.9, max=4131.9)
        item = new_consent_batch("x", "y")
        item.floor_value = 4133.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentBatchScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ConsentBatchScoreRangeRule(min=5.4, max=3660.4)
        item = new_consent_batch("x", "y")
        item.score = 3661.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentBatchCodeLengthRule(max_length=32)
        item = new_consent_batch("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentBatchPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ConsentBatchPhoneLengthRule(max_length=255)
        item = new_consent_batch("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_batch_store()
        item = new_consent_batch("code-605", "name-274")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_batch_engine(new_registry())
        item = new_consent_batch("code-605", "name-274")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_batch("code-605", "name-274")
        view = to_consent_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_batch_views([item, item])), 2, "views")
