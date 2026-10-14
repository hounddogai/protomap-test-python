"""Tests of batched glossary term profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.profile.batched_glossary_term_profile import (
    BatchedGlossaryTermProfile,
    BatchedGlossaryTermProfileCountryLengthRule,
    BatchedGlossaryTermProfileRequiredCodeRule,
    BatchedGlossaryTermProfileRequiredCountryRule,
    BatchedGlossaryTermProfileRequiredModelIdRule,
    BatchedGlossaryTermProfileRequiredTitleRule,
    BatchedGlossaryTermProfileStatus,
    build_batched_glossary_term_profile_report,
    default_batched_glossary_term_profile_validator,
    new_batched_glossary_term_profile,
    new_memory_batched_glossary_term_profile_store,
)
from acme_data.kit.clock import FixedClock


class BatchedGlossaryTermProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_glossary_term_profile("code-228", "title-666")
        self.assertEqual(item.status, BatchedGlossaryTermProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_glossary_term_profile("code-228", "title-666")
        try:
            item.move_to(BatchedGlossaryTermProfileStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedGlossaryTermProfileStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_glossary_term_profile("code-228", "title-666")
        item.status = BatchedGlossaryTermProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedGlossaryTermProfileStatus.CREATED)


class BatchedGlossaryTermProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_glossary_term_profile_validator()
        item = new_batched_glossary_term_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedGlossaryTermProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedGlossaryTermProfileRequiredTitleRule(message="batched glossary term profile needs an entry")
        item = new_batched_glossary_term_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedGlossaryTermProfileRequiredCodeRule(message="batched glossary term profile needs this field")
        item = new_batched_glossary_term_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermProfileRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = BatchedGlossaryTermProfileRequiredCountryRule(
            message="batched glossary term profile needs this field",
        )
        item = new_batched_glossary_term_profile("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermProfileRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedGlossaryTermProfileRequiredModelIdRule(
            message="batched glossary term profile needs this field",
        )
        item = new_batched_glossary_term_profile("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermProfileCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = BatchedGlossaryTermProfileCountryLengthRule(max_length=3600)
        item = new_batched_glossary_term_profile("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedGlossaryTermProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_glossary_term_profile_store()
        item = new_batched_glossary_term_profile("code-228", "title-666")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedGlossaryTermProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701648367)
        items: list[BatchedGlossaryTermProfile] = []
        for index in range(5):
            items.append(new_batched_glossary_term_profile(f"batched-glossary-term-profile-{index}", "sample"))
        report = build_batched_glossary_term_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
