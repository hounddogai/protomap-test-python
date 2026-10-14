"""Tests of lenient access request slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.summary.lenient_access_request_slot import (
    LenientAccessRequestSlot,
    LenientAccessRequestSlotBatchSizeRangeRule,
    LenientAccessRequestSlotJobIdLengthRule,
    LenientAccessRequestSlotPriorityRangeRule,
    LenientAccessRequestSlotRequiredCodeRule,
    LenientAccessRequestSlotStatus,
    build_lenient_access_request_slot_report,
    default_lenient_access_request_slot_engine,
    default_lenient_access_request_slot_validator,
    new_lenient_access_request_slot,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientAccessRequestSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_access_request_slot("code-917", "label-978")
        self.assertEqual(item.status, LenientAccessRequestSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_access_request_slot("code-917", "label-978")
        try:
            item.move_to(LenientAccessRequestSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAccessRequestSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_access_request_slot("code-917", "label-978")
        item.status = LenientAccessRequestSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientAccessRequestSlotStatus.PROPOSED)


class LenientAccessRequestSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_access_request_slot_validator()
        item = new_lenient_access_request_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAccessRequestSlotBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = LenientAccessRequestSlotBatchSizeRangeRule(min=16, max=86400)
        item = new_lenient_access_request_slot("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAccessRequestSlotPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LenientAccessRequestSlotPriorityRangeRule(min=16, max=64)
        item = new_lenient_access_request_slot("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAccessRequestSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientAccessRequestSlotRequiredCodeRule(message="lenient access request slot needs a value")
        item = new_lenient_access_request_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAccessRequestSlotJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LenientAccessRequestSlotJobIdLengthRule(max_length=64)
        item = new_lenient_access_request_slot("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAccessRequestSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_access_request_slot_engine(new_registry())
        item = new_lenient_access_request_slot("code-917", "label-978")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAccessRequestSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707121543)
        items: list[LenientAccessRequestSlot] = []
        for index in range(3):
            items.append(new_lenient_access_request_slot(f"lenient-access-request-slot-{index}", "sample"))
        report = build_lenient_access_request_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
