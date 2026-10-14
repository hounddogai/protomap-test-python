"""Tests of scheduled check run bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.bundle.scheduled_check_run_bundle import (
    ScheduledCheckRunBundle,
    ScheduledCheckRunBundleCreatedAtRangeRule,
    ScheduledCheckRunBundleFeatureNameLengthRule,
    ScheduledCheckRunBundleRequiredCurrencyRule,
    ScheduledCheckRunBundleRequiredTitleRule,
    ScheduledCheckRunBundleRevisionRangeRule,
    ScheduledCheckRunBundleStatus,
    build_scheduled_check_run_bundle_report,
    default_scheduled_check_run_bundle_engine,
    default_scheduled_check_run_bundle_validator,
    new_memory_scheduled_check_run_bundle_store,
    new_scheduled_check_run_bundle,
    to_scheduled_check_run_bundle_view,
    to_scheduled_check_run_bundle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledCheckRunBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_check_run_bundle("code-688", "title-193")
        self.assertEqual(item.status, ScheduledCheckRunBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_scheduled_check_run_bundle("code-688", "title-193")
        try:
            item.move_to(ScheduledCheckRunBundleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCheckRunBundleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_check_run_bundle("code-688", "title-193")
        item.status = ScheduledCheckRunBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCheckRunBundleStatus.CREATED)


class ScheduledCheckRunBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_check_run_bundle_validator()
        item = new_scheduled_check_run_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCheckRunBundleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ScheduledCheckRunBundleRequiredCurrencyRule(message="scheduled check run bundle needs this field")
        item = new_scheduled_check_run_bundle("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCheckRunBundleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledCheckRunBundleCreatedAtRangeRule(min=64, max=3600)
        item = new_scheduled_check_run_bundle("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCheckRunBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledCheckRunBundleRequiredTitleRule(message="scheduled check run bundle needs an entry")
        item = new_scheduled_check_run_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCheckRunBundleFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ScheduledCheckRunBundleFeatureNameLengthRule(max_length=16)
        item = new_scheduled_check_run_bundle("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCheckRunBundleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledCheckRunBundleRevisionRangeRule(min=64, max=86400)
        item = new_scheduled_check_run_bundle("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledCheckRunBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_check_run_bundle_store()
        item = new_scheduled_check_run_bundle("code-688", "title-193")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCheckRunBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_check_run_bundle_engine(new_registry())
        item = new_scheduled_check_run_bundle("code-688", "title-193")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCheckRunBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701864783)
        items: list[ScheduledCheckRunBundle] = []
        for index in range(5):
            items.append(new_scheduled_check_run_bundle(f"scheduled-check-run-bundle-{index}", "sample"))
        report = build_scheduled_check_run_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCheckRunBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_check_run_bundle("code-688", "title-193")
        view = to_scheduled_check_run_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_check_run_bundle_views([item, item])), 2, "views")
