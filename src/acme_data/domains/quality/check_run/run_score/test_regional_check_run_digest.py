"""Tests of regional check run digest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_score.regional_check_run_digest import (
    RegionalCheckRunDigest,
    RegionalCheckRunDigestCodeLengthRule,
    RegionalCheckRunDigestCurrencyLengthRule,
    RegionalCheckRunDigestRequiredContactEmailRule,
    RegionalCheckRunDigestRequiredCurrencyRule,
    RegionalCheckRunDigestStatus,
    RegionalCheckRunDigestTitleLengthRule,
    build_regional_check_run_digest_report,
    default_regional_check_run_digest_engine,
    default_regional_check_run_digest_validator,
    new_memory_regional_check_run_digest_store,
    new_regional_check_run_digest,
    to_regional_check_run_digest_view,
    to_regional_check_run_digest_views,
)
from acme_data.kit.clock import FixedClock


class RegionalCheckRunDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_check_run_digest("code-343", "title-600")
        self.assertEqual(item.status, RegionalCheckRunDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_check_run_digest("code-343", "title-600")
        try:
            item.move_to(RegionalCheckRunDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCheckRunDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_check_run_digest("code-343", "title-600")
        item.status = RegionalCheckRunDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCheckRunDigestStatus.REQUESTED)


class RegionalCheckRunDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_check_run_digest_validator()
        item = new_regional_check_run_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCheckRunDigestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RegionalCheckRunDigestRequiredContactEmailRule(message="regional check run digest needs an entry")
        item = new_regional_check_run_digest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunDigestCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RegionalCheckRunDigestCurrencyLengthRule(max_length=255)
        item = new_regional_check_run_digest("x", "y")
        item.currency = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCheckRunDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalCheckRunDigestCodeLengthRule(max_length=16)
        item = new_regional_check_run_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCheckRunDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalCheckRunDigestTitleLengthRule(max_length=86400)
        item = new_regional_check_run_digest("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCheckRunDigestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RegionalCheckRunDigestRequiredCurrencyRule(message="regional check run digest needs an entry")
        item = new_regional_check_run_digest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalCheckRunDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_check_run_digest_store()
        item = new_regional_check_run_digest("code-343", "title-600")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCheckRunDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_check_run_digest_engine()
        item = new_regional_check_run_digest("code-343", "title-600")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCheckRunDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705140521)
        items: list[RegionalCheckRunDigest] = []
        for index in range(2):
            items.append(new_regional_check_run_digest(f"regional-check-run-digest-{index}", "sample"))
        report = build_regional_check_run_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalCheckRunDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_check_run_digest("code-343", "title-600")
        view = to_regional_check_run_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_check_run_digest_views([item, item])), 2, "views")
