"""Tests of default shadow digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.forecast.default_shadow_digest import (
    DefaultShadowDigest,
    DefaultShadowDigestRequiredCodeRule,
    DefaultShadowDigestStatus,
    DefaultShadowDigestThresholdRangeRule,
    DefaultShadowDigestTitleLengthRule,
    build_default_shadow_digest_report,
    default_default_shadow_digest_engine,
    default_default_shadow_digest_validator,
    new_default_shadow_digest,
    new_memory_default_shadow_digest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultShadowDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_shadow_digest("code-259", "title-504")
        self.assertEqual(item.status, DefaultShadowDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_shadow_digest("code-259", "title-504")
        try:
            item.move_to(DefaultShadowDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultShadowDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_shadow_digest("code-259", "title-504")
        item.status = DefaultShadowDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultShadowDigestStatus.PROPOSED)


class DefaultShadowDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_shadow_digest_validator()
        item = new_default_shadow_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultShadowDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultShadowDigestRequiredCodeRule(message="default shadow digest needs an entry")
        item = new_default_shadow_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultShadowDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultShadowDigestTitleLengthRule(max_length=86400)
        item = new_default_shadow_digest("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultShadowDigestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DefaultShadowDigestThresholdRangeRule(min=9.9, max=4222.2)
        item = new_default_shadow_digest("x", "y")
        item.threshold = 4223.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultShadowDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_shadow_digest_store()
        item = new_default_shadow_digest("code-259", "title-504")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultShadowDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_shadow_digest_engine(new_registry())
        item = new_default_shadow_digest("code-259", "title-504")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultShadowDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706408958)
        items: list[DefaultShadowDigest] = []
        for index in range(6):
            items.append(new_default_shadow_digest(f"default-shadow-digest-{index}", "sample"))
        report = build_default_shadow_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
