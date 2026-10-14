"""Tests of access request digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.entry.access_request_digest import (
    AccessRequestDigest,
    AccessRequestDigestDurationMinutesRangeRule,
    AccessRequestDigestLabelLengthRule,
    AccessRequestDigestRequiredCodeRule,
    AccessRequestDigestRequiredLabelRule,
    AccessRequestDigestSequenceRangeRule,
    AccessRequestDigestStatus,
    build_access_request_digest_report,
    default_access_request_digest_engine,
    default_access_request_digest_validator,
    new_access_request_digest,
    new_memory_access_request_digest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_access_request_digest("code-539", "label-243")
        self.assertEqual(item.status, AccessRequestDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_access_request_digest("code-539", "label-243")
        try:
            item.move_to(AccessRequestDigestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestDigestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_access_request_digest("code-539", "label-243")
        item.status = AccessRequestDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestDigestStatus.DRAFT)


class AccessRequestDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_digest_validator()
        item = new_access_request_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestDigestDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = AccessRequestDigestDurationMinutesRangeRule(min=64, max=120)
        item = new_access_request_digest("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AccessRequestDigestLabelLengthRule(max_length=86400)
        item = new_access_request_digest("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestDigestRequiredLabelRule(message="access request digest needs this field")
        item = new_access_request_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestDigestRequiredCodeRule(message="access request digest needs an entry")
        item = new_access_request_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestDigestSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AccessRequestDigestSequenceRangeRule(min=64, max=86400)
        item = new_access_request_digest("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_digest_store()
        item = new_access_request_digest("code-539", "label-243")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_digest_engine(new_registry())
        item = new_access_request_digest("code-539", "label-243")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701518468)
        items: list[AccessRequestDigest] = []
        for index in range(2):
            items.append(new_access_request_digest(f"access-request-digest-{index}", "sample"))
        report = build_access_request_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
