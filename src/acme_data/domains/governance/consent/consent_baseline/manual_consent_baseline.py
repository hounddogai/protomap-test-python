"""Manual consent baselines: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.tier.fallback_purpose_schedule import (
    FallbackPurposeSchedule,
    fallback_purpose_schedule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualConsentBaselineStatus(StrEnum):
    """Where a manual consent baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualConsentBaseline:
    """A manual consent baseline as the consent team keeps it."""

    code: str
    title: str
    label: str
    column: str
    sample_rate: float
    phone: str
    status: ManualConsentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualConsentBaselineStatus) -> bool:
        match self.status:
            case ManualConsentBaselineStatus.PROPOSED:
                match next_:
                    case ManualConsentBaselineStatus.APPROVED:
                        return True
                return False
            case ManualConsentBaselineStatus.APPROVED:
                match next_:
                    case ManualConsentBaselineStatus.REJECTED | ManualConsentBaselineStatus.WITHDRAWN:
                        return True
                return False
            case ManualConsentBaselineStatus.REJECTED:
                match next_:
                    case ManualConsentBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ManualConsentBaseline:
        return ManualConsentBaseline(
            code=self.code,
            title=self.title,
            label=self.label,
            column=self.column,
            sample_rate=self.sample_rate,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_consent_baseline(code: str, title: str) -> ManualConsentBaseline:
    """Starts a manual consent baseline in status proposed."""
    return ManualConsentBaseline(
        code=code,
        title=title,
        label="",
        column="",
        sample_rate=0.0,
        phone="",
        status=ManualConsentBaselineStatus.PROPOSED,
    )


class ManualConsentBaselineRule(Protocol):
    """A rule a manual consent baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentBaseline) -> list[str]: ...


@dataclass
class ManualConsentBaselineRequiredCodeRule:
    message: str

    def check(self, item: ManualConsentBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentBaselineRequiredColumnRule:
    message: str

    def check(self, item: ManualConsentBaseline) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentBaselineSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsentBaseline) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsentBaselineRequiredTitleRule:
    message: str

    def check(self, item: ManualConsentBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentBaselineColumnLengthRule:
    max_length: int

    def check(self, item: ManualConsentBaseline) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentBaselineValidator:
    """Runs every rule of a manual consent baseline."""

    rules: list[ManualConsentBaselineRule]

    def validate(self, item: ManualConsentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_baseline_validator() -> ManualConsentBaselineValidator:
    return ManualConsentBaselineValidator(
        rules=[ManualConsentBaselineRequiredCodeRule(message="manual consent baseline needs a value"), ManualConsentBaselineRequiredColumnRule(message="manual consent baseline needs an entry"), ManualConsentBaselineSampleRateRangeRule(min=9.5, max=340.5), ManualConsentBaselineRequiredTitleRule(message="manual consent baseline needs an entry"), ManualConsentBaselineColumnLengthRule(max_length=32)],
    )


class ManualConsentBaselineStore(Protocol):
    """Keeps manual consent baselines by code."""

    def find(self, code: str) -> ManualConsentBaseline | None: ...

    def save(self, item: ManualConsentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsentBaseline]: ...


@dataclass
class MemoryManualConsentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsentBaseline]
    order: list[str]

    def find(self, code: str) -> ManualConsentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsentBaseline) -> None:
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

    def list(self) -> list[ManualConsentBaseline]:
        out: list[ManualConsentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consent_baseline_store() -> ManualConsentBaselineStore:
    return MemoryManualConsentBaselineStore(items={}, order=[])


@dataclass
class CachedManualConsentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsentBaselineStore
    entries: dict[str, ManualConsentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsentBaseline]:
        return self.inner.list()


def new_cached_manual_consent_baseline_store(
    inner: MemoryManualConsentBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualConsentBaselineStore:
    return CachedManualConsentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsentBaselineQuery:
    """Selects manual consent baselines. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsentBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsentBaseline]) -> list[ManualConsentBaseline]:
        matched: list[ManualConsentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consent_baselines(
    store: ManualConsentBaselineStore,
    query: ManualConsentBaselineQuery,
) -> list[ManualConsentBaseline]:
    return query.apply(store.list())


@dataclass
class ManualConsentBaselineView:
    """How screens and exports show a manual consent baseline."""

    code: str
    title_text: str
    label: str
    column: str
    sample_rate: str
    phone: str
    status_label: str


def to_manual_consent_baseline_view(item: ManualConsentBaseline) -> ManualConsentBaselineView:
    return ManualConsentBaselineView(
        code=item.code,
        title_text=item.title,
        label=item.label,
        column=truncate(item.column, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_consent_baseline_views(items: list[ManualConsentBaseline]) -> list[ManualConsentBaselineView]:
    views: list[ManualConsentBaselineView] = []
    for item in items:
        views.append(to_manual_consent_baseline_view(item))
    return views


def sum_manual_consent_baseline_view(view: ManualConsentBaselineView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


@dataclass
class ManualConsentBaselineCoordinator:
    """Moves manual consent baselines through their life cycle and keeps a journal of what it did."""

    store: ManualConsentBaselineStore
    validator: ManualConsentBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consent baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsentBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consent baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsentBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_manual_consent_baseline_coordinator(
    store: ManualConsentBaselineStore,
    clock: Clock,
) -> ManualConsentBaselineCoordinator:
    return ManualConsentBaselineCoordinator(
        store=store,
        validator=default_manual_consent_baseline_validator(),
        clock=clock,
        journal=[],
    )


def manual_consent_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_manual_consent_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_consent_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-consent-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_consent_baseline_code(code: str) -> str:
    """Puts a manual consent baseline code in its canonical MCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCB-"):
        return clean
    return f"MCB-{clean.replace(' ', '-')}"


def summarize_fallback_purpose_schedules_for_baseline(items: list[FallbackPurposeSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_manual_consent_baselines_from_schedule(
    items: list[FallbackPurposeSchedule],
) -> list[ManualConsentBaseline]:
    out: list[ManualConsentBaseline] = []
    for item in items:
        derived = new_manual_consent_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_manual_consent_baseline(item: ManualConsentBaseline) -> float:
    return fallback_purpose_schedule_weight(2, True)
