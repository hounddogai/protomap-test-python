"""Batched glossary term profiles: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedGlossaryTermProfileStatus(StrEnum):
    """Where a batched glossary term profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedGlossaryTermProfile:
    """A batched glossary term profile. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    country: str
    version: int
    null_ratio: float
    attempts: int
    model_id: str
    drift: float
    reviewer: str
    status: BatchedGlossaryTermProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGlossaryTermProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedGlossaryTermProfileStatus) -> bool:
        match self.status:
            case BatchedGlossaryTermProfileStatus.CREATED:
                return next_ == BatchedGlossaryTermProfileStatus.VALIDATED
            case BatchedGlossaryTermProfileStatus.VALIDATED:
                match next_:
                    case BatchedGlossaryTermProfileStatus.RETIRED:
                        return True
                return False
            case BatchedGlossaryTermProfileStatus.PUBLISHED:
                return next_ == BatchedGlossaryTermProfileStatus.RETIRED
        return False

    def move_to(self, next_: BatchedGlossaryTermProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched glossary term profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(float(self.sequence) + self.null_ratio, 2)

    def copy(self) -> BatchedGlossaryTermProfile:
        return BatchedGlossaryTermProfile(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            country=self.country,
            version=self.version,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            model_id=self.model_id,
            drift=self.drift,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_glossary_term_profile(code: str, title: str) -> BatchedGlossaryTermProfile:
    """Starts a batched glossary term profile in status created."""
    return BatchedGlossaryTermProfile(
        code=code,
        title=title,
        sequence=0,
        country="",
        version=0,
        null_ratio=0.0,
        attempts=0,
        model_id="",
        drift=0.0,
        reviewer="",
        status=BatchedGlossaryTermProfileStatus.CREATED,
    )


class BatchedGlossaryTermProfileRule(Protocol):
    """A rule a batched glossary term profile must pass. Check returns its problems, or none."""

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]: ...


@dataclass
class BatchedGlossaryTermProfileRequiredTitleRule:
    message: str

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermProfileRequiredCodeRule:
    message: str

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermProfileRequiredCountryRule:
    message: str

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermProfileCodePrefixRule:
    prefix: str

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedGlossaryTermProfileRequiredModelIdRule:
    message: str

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermProfileCountryLengthRule:
    max_length: int

    def check(self, item: BatchedGlossaryTermProfile) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedGlossaryTermProfileValidator:
    """Runs every rule of a batched glossary term profile."""

    rules: list[BatchedGlossaryTermProfileRule]

    def validate(self, item: BatchedGlossaryTermProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedGlossaryTermProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedGlossaryTermProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_glossary_term_profile_validator() -> BatchedGlossaryTermProfileValidator:
    return BatchedGlossaryTermProfileValidator(
        rules=[BatchedGlossaryTermProfileRequiredTitleRule(message="batched glossary term profile needs an entry"), BatchedGlossaryTermProfileRequiredCodeRule(message="batched glossary term profile needs an entry"), BatchedGlossaryTermProfileRequiredCountryRule(message="batched glossary term profile needs a value"), BatchedGlossaryTermProfileCodePrefixRule(prefix="Q"), BatchedGlossaryTermProfileRequiredModelIdRule(message="batched glossary term profile needs an entry"), BatchedGlossaryTermProfileCountryLengthRule(max_length=16)],
    )


class BatchedGlossaryTermProfileStore(Protocol):
    """Keeps batched glossary term profiles by code."""

    def find(self, code: str) -> BatchedGlossaryTermProfile | None: ...

    def save(self, item: BatchedGlossaryTermProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedGlossaryTermProfile]: ...


@dataclass
class MemoryBatchedGlossaryTermProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedGlossaryTermProfile]
    order: list[str]

    def find(self, code: str) -> BatchedGlossaryTermProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedGlossaryTermProfile) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[BatchedGlossaryTermProfile]:
        out: list[BatchedGlossaryTermProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_glossary_term_profile_store() -> BatchedGlossaryTermProfileStore:
    return MemoryBatchedGlossaryTermProfileStore(items={}, order=[])


@dataclass
class CachedBatchedGlossaryTermProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedGlossaryTermProfileStore
    entries: dict[str, BatchedGlossaryTermProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedGlossaryTermProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedGlossaryTermProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedGlossaryTermProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedGlossaryTermProfile]:
        return self.inner.list()


def new_cached_batched_glossary_term_profile_store(
    inner: MemoryBatchedGlossaryTermProfileStore,
    ttl: int,
    clock: Clock,
) -> BatchedGlossaryTermProfileStore:
    return CachedBatchedGlossaryTermProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedGlossaryTermProfileQuery:
    """Selects batched glossary term profiles. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedGlossaryTermProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedGlossaryTermProfile]) -> list[BatchedGlossaryTermProfile]:
        matched: list[BatchedGlossaryTermProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_glossary_term_profiles(
    store: BatchedGlossaryTermProfileStore,
    query: BatchedGlossaryTermProfileQuery,
) -> list[BatchedGlossaryTermProfile]:
    return query.apply(store.list())


@dataclass
class BatchedGlossaryTermProfileReport:
    """Totals of batched glossary term profiles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_glossary_term_profile_report(
    title: str,
    items: list[BatchedGlossaryTermProfile],
    clock: Clock,
) -> BatchedGlossaryTermProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedGlossaryTermProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_glossary_term_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_glossary_term_profile_code(code: str) -> str:
    """Puts a batched glossary term profile code in its canonical BGTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BGTP-"):
        return clean
    return f"BGTP-{clean.replace(' ', '-')}"


def probe_batched_glossary_term_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-glossary-term-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_glossary_term_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24134.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24134.0:
            break
        spent += amount
        accepted += 1
    return accepted
