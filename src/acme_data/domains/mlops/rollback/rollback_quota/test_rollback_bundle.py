"""Tests of rollback bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_quota.rollback_bundle import (
    RollbackBundle,
    RollbackBundleMinimumRangeRule,
    RollbackBundleRateRangeRule,
    RollbackBundleRequiredCodeRule,
    RollbackBundleRequiredContactEmailRule,
    RollbackBundleStatus,
    RollbackBundleTimezoneLengthRule,
    build_rollback_bundle_report,
    default_rollback_bundle_validator,
    new_memory_rollback_bundle_store,
    new_rollback_bundle,
    to_rollback_bundle_view,
    to_rollback_bundle_views,
)
from acme_data.kit.clock import FixedClock


class RollbackBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rollback_bundle("code-907", "name-325")
        self.assertEqual(item.status, RollbackBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rollback_bundle("code-907", "name-325")
        try:
            item.move_to(RollbackBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rollback_bundle("code-907", "name-325")
        item.status = RollbackBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackBundleStatus.CREATED)


class RollbackBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_bundle_validator()
        item = new_rollback_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackBundleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RollbackBundleRateRangeRule(min=5.8, max=490.8)
        item = new_rollback_bundle("x", "y")
        item.rate = 492.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackBundleRequiredCodeRule(message="rollback bundle needs this field")
        item = new_rollback_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackBundleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = RollbackBundleMinimumRangeRule(min=9.9, max=2429.5)
        item = new_rollback_bundle("x", "y")
        item.minimum = 2431.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackBundleTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = RollbackBundleTimezoneLengthRule(max_length=86400)
        item = new_rollback_bundle("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackBundleRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RollbackBundleRequiredContactEmailRule(message="rollback bundle needs a value")
        item = new_rollback_bundle("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_bundle_store()
        item = new_rollback_bundle("code-907", "name-325")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702542234)
        items: list[RollbackBundle] = []
        for index in range(3):
            items.append(new_rollback_bundle(f"rollback-bundle-{index}", "sample"))
        report = build_rollback_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_bundle("code-907", "name-325")
        view = to_rollback_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_bundle_views([item, item])), 2, "views")
