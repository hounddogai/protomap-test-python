"""Certification digests: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.estimate.glossary_term_estimate import GlossaryTermEstimate
from acme_data.domains.catalogops.glossary_term.estimate.glossary_term_forecast import glossary_term_forecast_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationDigestStatus(StrEnum):
    """Where a certification digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CertificationDigest:
    """The record of a certification digest and its current status."""

    code: str
    name: str
    budget: float
    sequence: int
    external_ref: str
    score: float
    sample_rate: float
    status: CertificationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CertificationDigestStatus) -> bool:
        match self.status:
            case CertificationDigestStatus.IDLE:
                match next_:
                    case CertificationDigestStatus.WARMING:
                        return True
                return False
            case CertificationDigestStatus.WARMING:
                match next_:
                    case CertificationDigestStatus.READY | CertificationDigestStatus.STOPPED:
                        return True
                return False
            case CertificationDigestStatus.READY:
                return next_ == CertificationDigestStatus.STOPPED
            case CertificationDigestStatus.DRAINING:
                return next_ == CertificationDigestStatus.STOPPED
        return False

    def move_to(self, next_: CertificationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.score + self.budget, 2)

    def copy(self) -> CertificationDigest:
        return CertificationDigest(
            code=self.code,
            name=self.name,
            budget=self.budget,
            sequence=self.sequence,
            external_ref=self.external_ref,
            score=self.score,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_digest(code: str, name: str) -> CertificationDigest:
    """Starts a certification digest in status idle."""
    return CertificationDigest(
        code=code,
        name=name,
        budget=0.0,
        sequence=0,
        external_ref="",
        score=0.0,
        sample_rate=0.0,
        status=CertificationDigestStatus.IDLE,
    )


class CertificationDigestRule(Protocol):
    """A rule a certification digest must pass. Check returns its problems, or none."""

    def check(self, item: CertificationDigest) -> list[str]: ...


@dataclass
class CertificationDigestRequiredExternalRefRule:
    message: str

    def check(self, item: CertificationDigest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationDigestNameLengthRule:
    max_length: int

    def check(self, item: CertificationDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationDigestRequiredCodeRule:
    message: str

    def check(self, item: CertificationDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationDigestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CertificationDigest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationDigestScoreRangeRule:
    min: float
    max: float

    def check(self, item: CertificationDigest) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class CertificationDigestAllowedNameRule:
    allowed: list[str]

    def check(self, item: CertificationDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class CertificationDigestValidator:
    """Runs every rule of a certification digest."""

    rules: list[CertificationDigestRule]

    def validate(self, item: CertificationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_digest_validator() -> CertificationDigestValidator:
    return CertificationDigestValidator(
        rules=[CertificationDigestRequiredExternalRefRule(message="certification digest needs an entry"), CertificationDigestNameLengthRule(max_length=3600), CertificationDigestRequiredCodeRule(message="certification digest needs this field"), CertificationDigestBudgetRangeRule(min=8.6, max=2047.5), CertificationDigestScoreRangeRule(min=0.6, max=108.8), CertificationDigestAllowedNameRule(allowed=[])],
    )


class CertificationDigestStore(Protocol):
    """Keeps certification digests by code."""

    def find(self, code: str) -> CertificationDigest | None: ...

    def save(self, item: CertificationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationDigest]: ...


@dataclass
class MemoryCertificationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationDigest]
    order: list[str]

    def find(self, code: str) -> CertificationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationDigest) -> None:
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

    def list(self) -> list[CertificationDigest]:
        out: list[CertificationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_digest_store() -> CertificationDigestStore:
    return MemoryCertificationDigestStore(items={}, order=[])


@dataclass
class CachedCertificationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationDigestStore
    entries: dict[str, CertificationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationDigest]:
        return self.inner.list()


def new_cached_certification_digest_store(
    inner: MemoryCertificationDigestStore,
    ttl: int,
    clock: Clock,
) -> CertificationDigestStore:
    return CachedCertificationDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationDigestQuery:
    """Selects certification digests. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationDigest]) -> list[CertificationDigest]:
        matched: list[CertificationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_digests(
    store: CertificationDigestStore,
    query: CertificationDigestQuery,
) -> list[CertificationDigest]:
    return query.apply(store.list())


@dataclass
class CertificationDigestView:
    """How screens and exports show a certification digest."""

    code: str
    name: str
    budget: str
    sequence: str
    external_ref: str
    score: str
    sample_rate: str
    status_label: str


def to_certification_digest_view(item: CertificationDigest) -> CertificationDigestView:
    return CertificationDigestView(
        code=item.code,
        name=item.name,
        budget=format(item.budget, ".2f"),
        sequence=str(item.sequence),
        external_ref=truncate(item.external_ref, 120),
        score=format(item.score, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_certification_digest_views(items: list[CertificationDigest]) -> list[CertificationDigestView]:
    views: list[CertificationDigestView] = []
    for item in items:
        views.append(to_certification_digest_view(item))
    return views


def sum_certification_digest_view(view: CertificationDigestView) -> float:
    parsed_budget = float(view.budget)
    parsed_sequence = int(view.sequence)
    parsed_score = float(view.score)
    return parsed_budget + float(parsed_sequence) + parsed_score


@dataclass
class CertificationDigestReport:
    """Totals of certification digests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_certification_digest_report(
    title: str,
    items: list[CertificationDigest],
    clock: Clock,
) -> CertificationDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CertificationDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationDigestWorkflow:
    """Moves certification digests through their life cycle and keeps a journal of what it did."""

    store: CertificationDigestStore
    validator: CertificationDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationDigestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationDigestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_certification_digest_workflow(store: CertificationDigestStore, clock: Clock) -> CertificationDigestWorkflow:
    return CertificationDigestWorkflow(
        store=store,
        validator=default_certification_digest_validator(),
        clock=clock,
        journal=[],
    )


def certification_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17716.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17716.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_certification_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_certification_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_glossary_term_estimates_for_digest(items: list[GlossaryTermEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_certification_digests_from_estimate(items: list[GlossaryTermEstimate]) -> list[CertificationDigest]:
    out: list[CertificationDigest] = []
    for item in items:
        derived = new_certification_digest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_certification_digest(item: CertificationDigest) -> str:
    return glossary_term_forecast_bucket(item.adjusted_exposure())
