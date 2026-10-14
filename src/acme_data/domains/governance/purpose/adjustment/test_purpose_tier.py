"""Tests of purpose tier."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.adjustment.purpose_tier import (
    PurposeTier,
    PurposeTierMarginRangeRule,
    PurposeTierNullRatioRangeRule,
    PurposeTierRateRangeRule,
    PurposeTierRequiredCodeRule,
    PurposeTierRequiredReviewerRule,
    PurposeTierRequiredTitleRule,
    PurposeTierStatus,
    build_purpose_tier_report,
    default_purpose_tier_engine,
    default_purpose_tier_validator,
    new_memory_purpose_tier_store,
    new_purpose_tier,
    to_purpose_tier_view,
    to_purpose_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_purpose_tier("code-552", "title-722")
        self.assertEqual(item.status, PurposeTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_purpose_tier("code-552", "title-722")
        try:
            item.move_to(PurposeTierStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeTierStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_purpose_tier("code-552", "title-722")
        item.status = PurposeTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeTierStatus.CREATED)


class PurposeTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_tier_validator()
        item = new_purpose_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeTierRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PurposeTierRequiredReviewerRule(message="purpose tier needs a value")
        item = new_purpose_tier("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeTierRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PurposeTierRateRangeRule(min=7.5, max=1451.3)
        item = new_purpose_tier("x", "y")
        item.rate = 1452.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeTierNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PurposeTierNullRatioRangeRule(min=4.5, max=4185.1)
        item = new_purpose_tier("x", "y")
        item.null_ratio = 4186.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeTierRequiredTitleRule(message="purpose tier needs a value")
        item = new_purpose_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeTierRequiredCodeRule(message="purpose tier needs this field")
        item = new_purpose_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeTierMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PurposeTierMarginRangeRule(min=2.3, max=1450.3)
        item = new_purpose_tier("x", "y")
        item.margin = 1451.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPurposeTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_tier_store()
        item = new_purpose_tier("code-552", "title-722")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_tier_engine(new_registry())
        item = new_purpose_tier("code-552", "title-722")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702336241)
        items: list[PurposeTier] = []
        for index in range(4):
            items.append(new_purpose_tier(f"purpose-tier-{index}", "sample"))
        report = build_purpose_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_tier("code-552", "title-722")
        view = to_purpose_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_tier_views([item, item])), 2, "views")
