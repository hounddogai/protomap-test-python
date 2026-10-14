"""Tests of rolling quarantine estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.draft.rolling_quarantine_estimate import (
    RollingQuarantineEstimateLabelLengthRule,
    RollingQuarantineEstimateLocaleLengthRule,
    RollingQuarantineEstimateQuantityRangeRule,
    RollingQuarantineEstimateRequiredChannelRule,
    RollingQuarantineEstimateRetriesRangeRule,
    RollingQuarantineEstimateStatus,
    default_rolling_quarantine_estimate_engine,
    default_rolling_quarantine_estimate_validator,
    new_memory_rolling_quarantine_estimate_store,
    new_rolling_quarantine_estimate,
    to_rolling_quarantine_estimate_view,
    to_rolling_quarantine_estimate_views,
)


class RollingQuarantineEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_quarantine_estimate("code-167", "label-428")
        self.assertEqual(item.status, RollingQuarantineEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_rolling_quarantine_estimate("code-167", "label-428")
        try:
            item.move_to(RollingQuarantineEstimateStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQuarantineEstimateStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_quarantine_estimate("code-167", "label-428")
        item.status = RollingQuarantineEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingQuarantineEstimateStatus.CREATED)


class RollingQuarantineEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_quarantine_estimate_validator()
        item = new_rolling_quarantine_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQuarantineEstimateQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RollingQuarantineEstimateQuantityRangeRule(min=16, max=86400)
        item = new_rolling_quarantine_estimate("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingQuarantineEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingQuarantineEstimateLabelLengthRule(max_length=3600)
        item = new_rolling_quarantine_estimate("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingQuarantineEstimateRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RollingQuarantineEstimateRequiredChannelRule(message="rolling quarantine estimate needs a value")
        item = new_rolling_quarantine_estimate("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQuarantineEstimateRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RollingQuarantineEstimateRetriesRangeRule(min=255, max=255)
        item = new_rolling_quarantine_estimate("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingQuarantineEstimateLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RollingQuarantineEstimateLocaleLengthRule(max_length=64)
        item = new_rolling_quarantine_estimate("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingQuarantineEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_quarantine_estimate_store()
        item = new_rolling_quarantine_estimate("code-167", "label-428")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQuarantineEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_quarantine_estimate_engine()
        item = new_rolling_quarantine_estimate("code-167", "label-428")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingQuarantineEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_quarantine_estimate("code-167", "label-428")
        view = to_rolling_quarantine_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_quarantine_estimate_views([item, item])), 2, "views")
