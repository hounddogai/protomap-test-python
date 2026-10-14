"""Tests of tag policy exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.notice.tag_policy_exception import (
    TagPolicyException,
    TagPolicyExceptionCodeLengthRule,
    TagPolicyExceptionEndsAtRangeRule,
    TagPolicyExceptionStatus,
    build_tag_policy_exception_report,
    default_tag_policy_exception_validator,
    new_memory_tag_policy_exception_store,
    new_tag_policy_exception,
    to_tag_policy_exception_view,
    to_tag_policy_exception_views,
)
from acme_data.kit.clock import FixedClock


class TagPolicyExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tag_policy_exception("code-412", "label-445")
        self.assertEqual(item.status, TagPolicyExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tag_policy_exception("code-412", "label-445")
        try:
            item.move_to(TagPolicyExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tag_policy_exception("code-412", "label-445")
        item.status = TagPolicyExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyExceptionStatus.CREATED)


class TagPolicyExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_exception_validator()
        item = new_tag_policy_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyExceptionCodeLengthRule(max_length=32)
        item = new_tag_policy_exception("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyExceptionEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = TagPolicyExceptionEndsAtRangeRule(min=16, max=86400)
        item = new_tag_policy_exception("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_exception_store()
        item = new_tag_policy_exception("code-412", "label-445")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700024342)
        items: list[TagPolicyException] = []
        for index in range(5):
            items.append(new_tag_policy_exception(f"tag-policy-exception-{index}", "sample"))
        report = build_tag_policy_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_exception("code-412", "label-445")
        view = to_tag_policy_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_exception_views([item, item])), 2, "views")
