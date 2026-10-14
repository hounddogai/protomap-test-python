"""Adaptive check run agreements: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.summary.profile_summary import ProfileSummary
from acme_data.domains.quality.profile.summary.rolling_profile_segment import rolling_profile_segment_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveCheckRunAgreementStatus(StrEnum):
    """Where a adaptive check run agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveCheckRunAgreement:
    """One adaptive check run agreement, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    amount: float
    discount: float
    status: AdaptiveCheckRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCheckRunAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCheckRunAgreementStatus) -> bool:
        match self.status:
            case AdaptiveCheckRunAgreementStatus.IDLE:
                match next_:
                    case AdaptiveCheckRunAgreementStatus.READY | AdaptiveCheckRunAgreementStatus.STOPPED:
                        return True
                return False
            case AdaptiveCheckRunAgreementStatus.WARMING:
                match next_:
                    case AdaptiveCheckRunAgreementStatus.READY | AdaptiveCheckRunAgreementStatus.STOPPED:
                        return True
                return False
            case AdaptiveCheckRunAgreementStatus.READY:
                return next_ == AdaptiveCheckRunAgreementStatus.DRAINING or next_ == AdaptiveCheckRunAgreementStatus.STOPPED
            case AdaptiveCheckRunAgreementStatus.DRAINING:
                match next_:
                    case AdaptiveCheckRunAgreementStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCheckRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive check run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.amount * float(self.schema_version), 2)

    def copy(self) -> AdaptiveCheckRunAgreement:
        return AdaptiveCheckRunAgreement(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            amount=self.amount,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_check_run_agreement(code: str, name: str) -> AdaptiveCheckRunAgreement:
    """Starts a adaptive check run agreement in status idle."""
    return AdaptiveCheckRunAgreement(
        code=code,
        name=name,
        schema_version=0,
        amount=0.0,
        discount=0.0,
        status=AdaptiveCheckRunAgreementStatus.IDLE,
    )


class AdaptiveCheckRunAgreementRule(Protocol):
    """A rule a adaptive check run agreement must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCheckRunAgreement) -> list[str]: ...


@dataclass
class AdaptiveCheckRunAgreementNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveCheckRunAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCheckRunAgreementSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCheckRunAgreement) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCheckRunAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveCheckRunAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class AdaptiveCheckRunAgreementValidator:
    """Runs every rule of a adaptive check run agreement."""

    rules: list[AdaptiveCheckRunAgreementRule]

    def validate(self, item: AdaptiveCheckRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCheckRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCheckRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_check_run_agreement_validator() -> AdaptiveCheckRunAgreementValidator:
    return AdaptiveCheckRunAgreementValidator(
        rules=[AdaptiveCheckRunAgreementNameLengthRule(max_length=120), AdaptiveCheckRunAgreementSchemaVersionRangeRule(min=64, max=86400), AdaptiveCheckRunAgreementAllowedCodeRule(allowed=["primary", "batched", "manual"])],
    )


class AdaptiveCheckRunAgreementStore(Protocol):
    """Keeps adaptive check run agreements by code."""

    def find(self, code: str) -> AdaptiveCheckRunAgreement | None: ...

    def save(self, item: AdaptiveCheckRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCheckRunAgreement]: ...


@dataclass
class MemoryAdaptiveCheckRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCheckRunAgreement]
    order: list[str]

    def find(self, code: str) -> AdaptiveCheckRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCheckRunAgreement) -> None:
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

    def list(self) -> list[AdaptiveCheckRunAgreement]:
        out: list[AdaptiveCheckRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_check_run_agreement_store() -> AdaptiveCheckRunAgreementStore:
    return MemoryAdaptiveCheckRunAgreementStore(items={}, order=[])


@dataclass
class CachedAdaptiveCheckRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCheckRunAgreementStore
    entries: dict[str, AdaptiveCheckRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCheckRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCheckRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCheckRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCheckRunAgreement]:
        return self.inner.list()


def new_cached_adaptive_check_run_agreement_store(
    inner: MemoryAdaptiveCheckRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCheckRunAgreementStore:
    return CachedAdaptiveCheckRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCheckRunAgreementQuery:
    """Selects adaptive check run agreements. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCheckRunAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCheckRunAgreement]) -> list[AdaptiveCheckRunAgreement]:
        matched: list[AdaptiveCheckRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_check_run_agreements(
    store: AdaptiveCheckRunAgreementStore,
    query: AdaptiveCheckRunAgreementQuery,
) -> list[AdaptiveCheckRunAgreement]:
    return query.apply(store.list())


@dataclass
class AdaptiveCheckRunAgreementView:
    """How screens and exports show a adaptive check run agreement."""

    code: str
    name_text: str
    schema_version: str
    amount: str
    discount: str
    status_label: str


def to_adaptive_check_run_agreement_view(item: AdaptiveCheckRunAgreement) -> AdaptiveCheckRunAgreementView:
    return AdaptiveCheckRunAgreementView(
        code=item.code,
        name_text=truncate(item.name, 80),
        schema_version=str(item.schema_version),
        amount=format(item.amount, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_check_run_agreement_views(
    items: list[AdaptiveCheckRunAgreement],
) -> list[AdaptiveCheckRunAgreementView]:
    views: list[AdaptiveCheckRunAgreementView] = []
    for item in items:
        views.append(to_adaptive_check_run_agreement_view(item))
    return views


def sum_adaptive_check_run_agreement_view(view: AdaptiveCheckRunAgreementView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_amount = float(view.amount)
    parsed_discount = float(view.discount)
    return float(parsed_schema_version) + parsed_amount + parsed_discount


@dataclass
class AdaptiveCheckRunAgreementWorkflow:
    """Moves adaptive check run agreements through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCheckRunAgreementStore
    validator: AdaptiveCheckRunAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCheckRunAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCheckRunAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_adaptive_check_run_agreement_workflow(
    store: AdaptiveCheckRunAgreementStore,
    clock: Clock,
) -> AdaptiveCheckRunAgreementWorkflow:
    return AdaptiveCheckRunAgreementWorkflow(
        store=store,
        validator=default_adaptive_check_run_agreement_validator(),
        clock=clock,
        journal=[],
    )


def merge_adaptive_check_run_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_check_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_adaptive_check_run_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-check-run-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_check_run_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_profile_summaries_for_agreement(items: list[ProfileSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_check_run_agreements_from_summary(
    items: list[ProfileSummary],
) -> list[AdaptiveCheckRunAgreement]:
    out: list[AdaptiveCheckRunAgreement] = []
    for item in items:
        derived = new_adaptive_check_run_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_adaptive_check_run_agreement(item: AdaptiveCheckRunAgreement) -> str:
    return rolling_profile_segment_bucket(item.adjusted_exposure())
