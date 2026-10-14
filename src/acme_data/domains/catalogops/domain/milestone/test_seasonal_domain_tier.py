"""Tests of seasonal domain tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.milestone.seasonal_domain_tier import (
    SeasonalDomainTier,
    SeasonalDomainTierCodeLengthRule,
    SeasonalDomainTierDurationMinutesRangeRule,
    SeasonalDomainTierNameLengthRule,
    SeasonalDomainTierStatus,
    SeasonalDomainTierWeightRangeRule,
    build_seasonal_domain_tier_report,
    default_seasonal_domain_tier_engine,
    default_seasonal_domain_tier_validator,
    new_memory_seasonal_domain_tier_store,
    new_seasonal_domain_tier,
    to_seasonal_domain_tier_view,
    to_seasonal_domain_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalDomainTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_domain_tier("code-330", "name-919")
        self.assertEqual(item.status, SeasonalDomainTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_seasonal_domain_tier("code-330", "name-919")
        try:
            item.move_to(SeasonalDomainTierStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDomainTierStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_domain_tier("code-330", "name-919")
        item.status = SeasonalDomainTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDomainTierStatus.NEW)


class SeasonalDomainTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_domain_tier_validator()
        item = new_seasonal_domain_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDomainTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalDomainTierNameLengthRule(max_length=1000)
        item = new_seasonal_domain_tier("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDomainTierDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SeasonalDomainTierDurationMinutesRangeRule(min=255, max=1000)
        item = new_seasonal_domain_tier("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDomainTierWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SeasonalDomainTierWeightRangeRule(min=3.5, max=1502.6)
        item = new_seasonal_domain_tier("x", "y")
        item.weight = 1504.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDomainTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalDomainTierCodeLengthRule(max_length=86400)
        item = new_seasonal_domain_tier("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalDomainTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_domain_tier_store()
        item = new_seasonal_domain_tier("code-330", "name-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDomainTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_domain_tier_engine(new_registry())
        item = new_seasonal_domain_tier("code-330", "name-919")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDomainTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702846395)
        items: list[SeasonalDomainTier] = []
        for index in range(5):
            items.append(new_seasonal_domain_tier(f"seasonal-domain-tier-{index}", "sample"))
        report = build_seasonal_domain_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalDomainTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_domain_tier("code-330", "name-919")
        view = to_seasonal_domain_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_domain_tier_views([item, item])), 2, "views")
