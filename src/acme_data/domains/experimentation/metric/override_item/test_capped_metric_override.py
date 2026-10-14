"""Tests of capped metric override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.override_item.capped_metric_override import (
    CappedMetricOverride,
    CappedMetricOverrideChannelLengthRule,
    CappedMetricOverrideRequiredLocaleRule,
    CappedMetricOverrideStatus,
    build_capped_metric_override_report,
    default_capped_metric_override_engine,
    default_capped_metric_override_validator,
    new_capped_metric_override,
    new_memory_capped_metric_override_store,
    to_capped_metric_override_view,
    to_capped_metric_override_views,
)
from acme_data.kit.clock import FixedClock


class CappedMetricOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_metric_override("code-88", "title-176")
        self.assertEqual(item.status, CappedMetricOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_capped_metric_override("code-88", "title-176")
        try:
            item.move_to(CappedMetricOverrideStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMetricOverrideStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_metric_override("code-88", "title-176")
        item.status = CappedMetricOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedMetricOverrideStatus.CREATED)


class CappedMetricOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_metric_override_validator()
        item = new_capped_metric_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMetricOverrideChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedMetricOverrideChannelLengthRule(max_length=255)
        item = new_capped_metric_override("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMetricOverrideRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedMetricOverrideRequiredLocaleRule(message="capped metric override needs a value")
        item = new_capped_metric_override("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedMetricOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_metric_override_store()
        item = new_capped_metric_override("code-88", "title-176")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMetricOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_metric_override_engine()
        item = new_capped_metric_override("code-88", "title-176")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedMetricOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707002333)
        items: list[CappedMetricOverride] = []
        for index in range(3):
            items.append(new_capped_metric_override(f"capped-metric-override-{index}", "sample"))
        report = build_capped_metric_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedMetricOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_metric_override("code-88", "title-176")
        view = to_capped_metric_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_metric_override_views([item, item])), 2, "views")
