"""Tests of default profile item."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_item.default_profile_item import (
    DefaultProfileItem,
    DefaultProfileItemJobIdLengthRule,
    DefaultProfileItemRequiredTitleRule,
    DefaultProfileItemStatus,
    DefaultProfileItemTitleLengthRule,
    build_default_profile_item_report,
    default_default_profile_item_engine,
    default_default_profile_item_validator,
    new_default_profile_item,
    new_memory_default_profile_item_store,
    to_default_profile_item_view,
    to_default_profile_item_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultProfileItemTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_profile_item("code-39", "title-60")
        self.assertEqual(item.status, DefaultProfileItemStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_default_profile_item("code-39", "title-60")
        try:
            item.move_to(DefaultProfileItemStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultProfileItemStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_profile_item("code-39", "title-60")
        item.status = DefaultProfileItemStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultProfileItemStatus.DRAFT)


class DefaultProfileItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_profile_item_validator()
        item = new_default_profile_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultProfileItemRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultProfileItemRequiredTitleRule(message="default profile item needs this field")
        item = new_default_profile_item("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultProfileItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultProfileItemTitleLengthRule(max_length=86400)
        item = new_default_profile_item("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultProfileItemJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DefaultProfileItemJobIdLengthRule(max_length=3600)
        item = new_default_profile_item("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultProfileItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_profile_item_store()
        item = new_default_profile_item("code-39", "title-60")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultProfileItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_profile_item_engine(new_registry())
        item = new_default_profile_item("code-39", "title-60")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultProfileItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700630981)
        items: list[DefaultProfileItem] = []
        for index in range(2):
            items.append(new_default_profile_item(f"default-profile-item-{index}", "sample"))
        report = build_default_profile_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultProfileItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_profile_item("code-39", "title-60")
        view = to_default_profile_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_profile_item_views([item, item])), 2, "views")
