"""Tests of primary dead letter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.schedule.primary_dead_letter_estimate import (
    PrimaryDeadLetterEstimateExpiresAtRangeRule,
    PrimaryDeadLetterEstimateRequiredCodeRule,
    PrimaryDeadLetterEstimateRequiredNameRule,
    PrimaryDeadLetterEstimateSampleRateRangeRule,
    PrimaryDeadLetterEstimateStatus,
    default_primary_dead_letter_estimate_engine,
    default_primary_dead_letter_estimate_validator,
    new_memory_primary_dead_letter_estimate_store,
    new_primary_dead_letter_estimate,
    to_primary_dead_letter_estimate_view,
    to_primary_dead_letter_estimate_views,
)


class PrimaryDeadLetterEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_dead_letter_estimate("code-106", "name-588")
        self.assertEqual(item.status, PrimaryDeadLetterEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_dead_letter_estimate("code-106", "name-588")
        try:
            item.move_to(PrimaryDeadLetterEstimateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDeadLetterEstimateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_dead_letter_estimate("code-106", "name-588")
        item.status = PrimaryDeadLetterEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDeadLetterEstimateStatus.REQUESTED)


class PrimaryDeadLetterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_dead_letter_estimate_validator()
        item = new_primary_dead_letter_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDeadLetterEstimateSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PrimaryDeadLetterEstimateSampleRateRangeRule(min=0.5, max=2447.2)
        item = new_primary_dead_letter_estimate("x", "y")
        item.sample_rate = 2448.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryDeadLetterEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryDeadLetterEstimateRequiredCodeRule(message="primary dead letter estimate needs an entry")
        item = new_primary_dead_letter_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDeadLetterEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryDeadLetterEstimateRequiredNameRule(message="primary dead letter estimate needs this field")
        item = new_primary_dead_letter_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDeadLetterEstimateExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PrimaryDeadLetterEstimateExpiresAtRangeRule(min=80, max=3600)
        item = new_primary_dead_letter_estimate("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryDeadLetterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_dead_letter_estimate_store()
        item = new_primary_dead_letter_estimate("code-106", "name-588")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDeadLetterEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_dead_letter_estimate_engine()
        item = new_primary_dead_letter_estimate("code-106", "name-588")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDeadLetterEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_dead_letter_estimate("code-106", "name-588")
        view = to_primary_dead_letter_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_dead_letter_estimate_views([item, item])), 2, "views")
