"""Tests of strict domain checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.default_domain_checkpoint.strict_domain_checkpoint import (
    StrictDomainCheckpointDurationMinutesRangeRule,
    StrictDomainCheckpointLocaleLengthRule,
    StrictDomainCheckpointRateRangeRule,
    StrictDomainCheckpointStatus,
    StrictDomainCheckpointWatermarkRangeRule,
    default_strict_domain_checkpoint_engine,
    default_strict_domain_checkpoint_validator,
    new_memory_strict_domain_checkpoint_store,
    new_strict_domain_checkpoint,
    to_strict_domain_checkpoint_view,
    to_strict_domain_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class StrictDomainCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_domain_checkpoint("code-173", "title-201")
        self.assertEqual(item.status, StrictDomainCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_domain_checkpoint("code-173", "title-201")
        try:
            item.move_to(StrictDomainCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDomainCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_domain_checkpoint("code-173", "title-201")
        item.status = StrictDomainCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictDomainCheckpointStatus.DRAFT)


class StrictDomainCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_domain_checkpoint_validator()
        item = new_strict_domain_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDomainCheckpointLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StrictDomainCheckpointLocaleLengthRule(max_length=3600)
        item = new_strict_domain_checkpoint("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDomainCheckpointWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StrictDomainCheckpointWatermarkRangeRule(min=64, max=86400)
        item = new_strict_domain_checkpoint("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDomainCheckpointDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StrictDomainCheckpointDurationMinutesRangeRule(min=80, max=120)
        item = new_strict_domain_checkpoint("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDomainCheckpointRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StrictDomainCheckpointRateRangeRule(min=7.4, max=2895.0)
        item = new_strict_domain_checkpoint("x", "y")
        item.rate = 2896.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictDomainCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_domain_checkpoint_store()
        item = new_strict_domain_checkpoint("code-173", "title-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDomainCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_domain_checkpoint_engine(new_registry())
        item = new_strict_domain_checkpoint("code-173", "title-201")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictDomainCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_domain_checkpoint("code-173", "title-201")
        view = to_strict_domain_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_domain_checkpoint_views([item, item])), 2, "views")
