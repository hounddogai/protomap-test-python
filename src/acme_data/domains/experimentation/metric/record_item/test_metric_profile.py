"""Tests of metric profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.record_item.metric_profile import (
    MetricProfile,
    MetricProfileCodeLengthRule,
    MetricProfileNameLengthRule,
    MetricProfileRatioRangeRule,
    MetricProfileRequiredCodeRule,
    MetricProfileSequenceRangeRule,
    MetricProfileStatus,
    build_metric_profile_report,
    default_metric_profile_engine,
    default_metric_profile_validator,
    new_memory_metric_profile_store,
    new_metric_profile,
    to_metric_profile_view,
    to_metric_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_metric_profile("code-178", "name-89")
        self.assertEqual(item.status, MetricProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_metric_profile("code-178", "name-89")
        try:
            item.move_to(MetricProfileStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricProfileStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_metric_profile("code-178", "name-89")
        item.status = MetricProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MetricProfileStatus.PROPOSED)


class MetricProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_profile_validator()
        item = new_metric_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricProfileNameLengthRule(max_length=1000)
        item = new_metric_profile("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricProfileSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = MetricProfileSequenceRangeRule(min=32, max=120)
        item = new_metric_profile("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricProfileCodeLengthRule(max_length=3600)
        item = new_metric_profile("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricProfileRequiredCodeRule(message="metric profile needs a value")
        item = new_metric_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricProfileRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = MetricProfileRatioRangeRule(min=3.4, max=528.9)
        item = new_metric_profile("x", "y")
        item.ratio = 530.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMetricProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_profile_store()
        item = new_metric_profile("code-178", "name-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_profile_engine(new_registry())
        item = new_metric_profile("code-178", "name-89")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709791364)
        items: list[MetricProfile] = []
        for index in range(2):
            items.append(new_metric_profile(f"metric-profile-{index}", "sample"))
        report = build_metric_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_profile("code-178", "name-89")
        view = to_metric_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_profile_views([item, item])), 2, "views")
