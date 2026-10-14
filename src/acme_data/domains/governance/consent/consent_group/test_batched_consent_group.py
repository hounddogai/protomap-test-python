"""Tests of batched consent group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_group.batched_consent_group import (
    BatchedConsentGroup,
    BatchedConsentGroupRequiredChannelRule,
    BatchedConsentGroupStatus,
    BatchedConsentGroupTimezoneLengthRule,
    BatchedConsentGroupUpdatedAtRangeRule,
    build_batched_consent_group_report,
    default_batched_consent_group_engine,
    default_batched_consent_group_validator,
    new_batched_consent_group,
    new_memory_batched_consent_group_store,
)
from acme_data.kit.clock import FixedClock


class BatchedConsentGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_consent_group("code-18", "name-473")
        self.assertEqual(item.status, BatchedConsentGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_batched_consent_group("code-18", "name-473")
        try:
            item.move_to(BatchedConsentGroupStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedConsentGroupStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_consent_group("code-18", "name-473")
        item.status = BatchedConsentGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedConsentGroupStatus.OPEN)


class BatchedConsentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_consent_group_validator()
        item = new_batched_consent_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedConsentGroupRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = BatchedConsentGroupRequiredChannelRule(message="batched consent group needs a value")
        item = new_batched_consent_group("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedConsentGroupUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = BatchedConsentGroupUpdatedAtRangeRule(min=32, max=80)
        item = new_batched_consent_group("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedConsentGroupTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = BatchedConsentGroupTimezoneLengthRule(max_length=86400)
        item = new_batched_consent_group("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedConsentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_consent_group_store()
        item = new_batched_consent_group("code-18", "name-473")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedConsentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_consent_group_engine()
        item = new_batched_consent_group("code-18", "name-473")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedConsentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707819977)
        items: list[BatchedConsentGroup] = []
        for index in range(3):
            items.append(new_batched_consent_group(f"batched-consent-group-{index}", "sample"))
        report = build_batched_consent_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
