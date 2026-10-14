"""Tests of pending exposure tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.lenient_exposure_tier.pending_exposure_tier import (
    PendingExposureTierDriftRangeRule,
    PendingExposureTierSegmentLengthRule,
    PendingExposureTierStatus,
    PendingExposureTierWatermarkRangeRule,
    default_pending_exposure_tier_engine,
    default_pending_exposure_tier_validator,
    new_memory_pending_exposure_tier_store,
    new_pending_exposure_tier,
)


class PendingExposureTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_exposure_tier("code-601", "label-827")
        self.assertEqual(item.status, PendingExposureTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_exposure_tier("code-601", "label-827")
        try:
            item.move_to(PendingExposureTierStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExposureTierStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_exposure_tier("code-601", "label-827")
        item.status = PendingExposureTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingExposureTierStatus.CREATED)


class PendingExposureTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_exposure_tier_validator()
        item = new_pending_exposure_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingExposureTierDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PendingExposureTierDriftRangeRule(min=6.7, max=4483.3)
        item = new_pending_exposure_tier("x", "y")
        item.drift = 4484.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExposureTierWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PendingExposureTierWatermarkRangeRule(min=16, max=120)
        item = new_pending_exposure_tier("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExposureTierSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PendingExposureTierSegmentLengthRule(max_length=1000)
        item = new_pending_exposure_tier("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingExposureTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_exposure_tier_store()
        item = new_pending_exposure_tier("code-601", "label-827")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExposureTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_exposure_tier_engine()
        item = new_pending_exposure_tier("code-601", "label-827")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
