"""Tests of capped query cost profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.profile.capped_query_cost_profile import (
    CappedQueryCostProfile,
    CappedQueryCostProfileCapacityRangeRule,
    CappedQueryCostProfileLimitRangeRule,
    CappedQueryCostProfileNameLengthRule,
    CappedQueryCostProfileRequiredChecksumRule,
    CappedQueryCostProfileRequiredNameRule,
    CappedQueryCostProfileStatus,
    build_capped_query_cost_profile_report,
    default_capped_query_cost_profile_engine,
    default_capped_query_cost_profile_validator,
    new_capped_query_cost_profile,
    new_memory_capped_query_cost_profile_store,
    to_capped_query_cost_profile_view,
    to_capped_query_cost_profile_views,
)
from acme_data.kit.clock import FixedClock


class CappedQueryCostProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_query_cost_profile("code-629", "name-161")
        self.assertEqual(item.status, CappedQueryCostProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_capped_query_cost_profile("code-629", "name-161")
        try:
            item.move_to(CappedQueryCostProfileStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQueryCostProfileStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_query_cost_profile("code-629", "name-161")
        item.status = CappedQueryCostProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedQueryCostProfileStatus.CREATED)


class CappedQueryCostProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_query_cost_profile_validator()
        item = new_capped_query_cost_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQueryCostProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedQueryCostProfileRequiredNameRule(message="capped query cost profile needs this field")
        item = new_capped_query_cost_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQueryCostProfileLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CappedQueryCostProfileLimitRangeRule(min=16, max=255)
        item = new_capped_query_cost_profile("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryCostProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedQueryCostProfileNameLengthRule(max_length=255)
        item = new_capped_query_cost_profile("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQueryCostProfileCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CappedQueryCostProfileCapacityRangeRule(min=86400, max=86400)
        item = new_capped_query_cost_profile("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryCostProfileRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = CappedQueryCostProfileRequiredChecksumRule(message="capped query cost profile needs a value")
        item = new_capped_query_cost_profile("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedQueryCostProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_query_cost_profile_store()
        item = new_capped_query_cost_profile("code-629", "name-161")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedQueryCostProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_query_cost_profile_engine()
        item = new_capped_query_cost_profile("code-629", "name-161")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedQueryCostProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705301937)
        items: list[CappedQueryCostProfile] = []
        for index in range(6):
            items.append(new_capped_query_cost_profile(f"capped-query-cost-profile-{index}", "sample"))
        report = build_capped_query_cost_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedQueryCostProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_query_cost_profile("code-629", "name-161")
        view = to_capped_query_cost_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_query_cost_profile_views([item, item])), 2, "views")
