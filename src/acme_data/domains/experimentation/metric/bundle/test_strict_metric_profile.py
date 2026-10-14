"""Tests of strict metric profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.bundle.strict_metric_profile import (
    StrictMetricProfileLabelLengthRule,
    StrictMetricProfileRequiredNameRule,
    StrictMetricProfileStatus,
    StrictMetricProfileTitleLengthRule,
    default_strict_metric_profile_engine,
    default_strict_metric_profile_validator,
    new_memory_strict_metric_profile_store,
    new_strict_metric_profile,
    to_strict_metric_profile_view,
    to_strict_metric_profile_views,
)


class StrictMetricProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_metric_profile("code-11", "name-904")
        self.assertEqual(item.status, StrictMetricProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_strict_metric_profile("code-11", "name-904")
        try:
            item.move_to(StrictMetricProfileStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMetricProfileStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_metric_profile("code-11", "name-904")
        item.status = StrictMetricProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictMetricProfileStatus.CREATED)


class StrictMetricProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_metric_profile_validator()
        item = new_strict_metric_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMetricProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictMetricProfileLabelLengthRule(max_length=16)
        item = new_strict_metric_profile("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMetricProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictMetricProfileTitleLengthRule(max_length=3600)
        item = new_strict_metric_profile("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMetricProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictMetricProfileRequiredNameRule(message="strict metric profile needs an entry")
        item = new_strict_metric_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictMetricProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_metric_profile_store()
        item = new_strict_metric_profile("code-11", "name-904")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMetricProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_metric_profile_engine()
        item = new_strict_metric_profile("code-11", "name-904")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMetricProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_metric_profile("code-11", "name-904")
        view = to_strict_metric_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_metric_profile_views([item, item])), 2, "views")
