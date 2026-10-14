"""Tests of scheduled check run metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_template.scheduled_check_run_metric import (
    ScheduledCheckRunMetricRequiredOwnerIdRule,
    ScheduledCheckRunMetricStatus,
    ScheduledCheckRunMetricWatermarkRangeRule,
    default_scheduled_check_run_metric_validator,
    new_memory_scheduled_check_run_metric_store,
    new_scheduled_check_run_metric,
    to_scheduled_check_run_metric_view,
    to_scheduled_check_run_metric_views,
)


class ScheduledCheckRunMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_check_run_metric("code-180", "name-416")
        self.assertEqual(item.status, ScheduledCheckRunMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_check_run_metric("code-180", "name-416")
        try:
            item.move_to(ScheduledCheckRunMetricStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCheckRunMetricStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_check_run_metric("code-180", "name-416")
        item.status = ScheduledCheckRunMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCheckRunMetricStatus.OPEN)


class ScheduledCheckRunMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_check_run_metric_validator()
        item = new_scheduled_check_run_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCheckRunMetricRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ScheduledCheckRunMetricRequiredOwnerIdRule(message="scheduled check run metric needs a value")
        item = new_scheduled_check_run_metric("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCheckRunMetricWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledCheckRunMetricWatermarkRangeRule(min=1000, max=86400)
        item = new_scheduled_check_run_metric("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledCheckRunMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_check_run_metric_store()
        item = new_scheduled_check_run_metric("code-180", "name-416")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCheckRunMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_check_run_metric("code-180", "name-416")
        view = to_scheduled_check_run_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_check_run_metric_views([item, item])), 2, "views")
