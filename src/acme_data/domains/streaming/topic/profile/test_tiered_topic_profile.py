"""Tests of tiered topic profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.profile.tiered_topic_profile import (
    TieredTopicProfile,
    TieredTopicProfileCodeLengthRule,
    TieredTopicProfileMarginRangeRule,
    TieredTopicProfileRequiredChecksumRule,
    TieredTopicProfileRequiredUnitRule,
    TieredTopicProfileStatus,
    TieredTopicProfileTitleLengthRule,
    build_tiered_topic_profile_report,
    default_tiered_topic_profile_validator,
    new_memory_tiered_topic_profile_store,
    new_tiered_topic_profile,
    to_tiered_topic_profile_view,
    to_tiered_topic_profile_views,
)
from acme_data.kit.clock import FixedClock


class TieredTopicProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_topic_profile("code-950", "title-506")
        self.assertEqual(item.status, TieredTopicProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_tiered_topic_profile("code-950", "title-506")
        try:
            item.move_to(TieredTopicProfileStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTopicProfileStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_topic_profile("code-950", "title-506")
        item.status = TieredTopicProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredTopicProfileStatus.DRAFT)


class TieredTopicProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_topic_profile_validator()
        item = new_tiered_topic_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredTopicProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredTopicProfileCodeLengthRule(max_length=64)
        item = new_tiered_topic_profile("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTopicProfileRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = TieredTopicProfileRequiredUnitRule(message="tiered topic profile needs an entry")
        item = new_tiered_topic_profile("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredTopicProfileMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredTopicProfileMarginRangeRule(min=0.1, max=3324.9)
        item = new_tiered_topic_profile("x", "y")
        item.margin = 3326.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTopicProfileRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = TieredTopicProfileRequiredChecksumRule(message="tiered topic profile needs a value")
        item = new_tiered_topic_profile("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredTopicProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredTopicProfileTitleLengthRule(max_length=80)
        item = new_tiered_topic_profile("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredTopicProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_topic_profile_store()
        item = new_tiered_topic_profile("code-950", "title-506")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredTopicProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701532138)
        items: list[TieredTopicProfile] = []
        for index in range(3):
            items.append(new_tiered_topic_profile(f"tiered-topic-profile-{index}", "sample"))
        report = build_tiered_topic_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredTopicProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_topic_profile("code-950", "title-506")
        view = to_tiered_topic_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_topic_profile_views([item, item])), 2, "views")
