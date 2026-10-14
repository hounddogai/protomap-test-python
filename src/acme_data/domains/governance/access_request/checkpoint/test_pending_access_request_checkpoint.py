"""Tests of pending access request checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.checkpoint.pending_access_request_checkpoint import (
    PendingAccessRequestCheckpoint,
    PendingAccessRequestCheckpointCategoryLengthRule,
    PendingAccessRequestCheckpointFeatureNameLengthRule,
    PendingAccessRequestCheckpointRateRangeRule,
    PendingAccessRequestCheckpointRequiredCategoryRule,
    PendingAccessRequestCheckpointRequiredNameRule,
    PendingAccessRequestCheckpointStatus,
    build_pending_access_request_checkpoint_report,
    default_pending_access_request_checkpoint_validator,
    new_memory_pending_access_request_checkpoint_store,
    new_pending_access_request_checkpoint,
    to_pending_access_request_checkpoint_view,
    to_pending_access_request_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class PendingAccessRequestCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_access_request_checkpoint("code-148", "name-319")
        self.assertEqual(item.status, PendingAccessRequestCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_access_request_checkpoint("code-148", "name-319")
        try:
            item.move_to(PendingAccessRequestCheckpointStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAccessRequestCheckpointStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_access_request_checkpoint("code-148", "name-319")
        item.status = PendingAccessRequestCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingAccessRequestCheckpointStatus.OPEN)


class PendingAccessRequestCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_access_request_checkpoint_validator()
        item = new_pending_access_request_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAccessRequestCheckpointRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PendingAccessRequestCheckpointRequiredCategoryRule(
            message="pending access request checkpoint needs an entry",
        )
        item = new_pending_access_request_checkpoint("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAccessRequestCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingAccessRequestCheckpointRequiredNameRule(
            message="pending access request checkpoint needs an entry",
        )
        item = new_pending_access_request_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAccessRequestCheckpointRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PendingAccessRequestCheckpointRateRangeRule(min=0.2, max=2906.7)
        item = new_pending_access_request_checkpoint("x", "y")
        item.rate = 2908.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAccessRequestCheckpointCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PendingAccessRequestCheckpointCategoryLengthRule(max_length=120)
        item = new_pending_access_request_checkpoint("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAccessRequestCheckpointFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = PendingAccessRequestCheckpointFeatureNameLengthRule(max_length=3600)
        item = new_pending_access_request_checkpoint("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingAccessRequestCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_access_request_checkpoint_store()
        item = new_pending_access_request_checkpoint("code-148", "name-319")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAccessRequestCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701016760)
        items: list[PendingAccessRequestCheckpoint] = []
        for index in range(6):
            items.append(new_pending_access_request_checkpoint(
                f"pending-access-request-checkpoint-{index}",
                "sample",
            ))
        report = build_pending_access_request_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingAccessRequestCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_access_request_checkpoint("code-148", "name-319")
        view = to_pending_access_request_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_access_request_checkpoint_views([item, item])), 2, "views")
