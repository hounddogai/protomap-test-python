"""Domain baselines: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.checkpoint.domain_audit import domain_audit_weight
from acme_data.domains.catalogops.domain.checkpoint.domain_profile import DomainProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DomainBaselineStatus(StrEnum):
    """Where a domain baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainBaseline:
    """A domain baseline. Its code is unique within a tenant."""

    code: str
    name: str
    revision: int
    archived: bool
    timezone: str
    sample_rate: float
    drift: float
    feature_name: str
    status: DomainBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainBaselineStatus) -> bool:
        match self.status:
            case DomainBaselineStatus.PLANNED:
                return next_ == DomainBaselineStatus.SCHEDULED
            case DomainBaselineStatus.SCHEDULED:
                match next_:
                    case DomainBaselineStatus.IN_PROGRESS | DomainBaselineStatus.CANCELLED:
                        return True
                return False
            case DomainBaselineStatus.IN_PROGRESS:
                match next_:
                    case DomainBaselineStatus.CANCELLED:
                        return True
                return False
            case DomainBaselineStatus.COMPLETED:
                match next_:
                    case DomainBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.revision) - self.drift, 2)

    def copy(self) -> DomainBaseline:
        return DomainBaseline(
            code=self.code,
            name=self.name,
            revision=self.revision,
            archived=self.archived,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            drift=self.drift,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_domain_baseline(code: str, name: str) -> DomainBaseline:
    """Starts a domain baseline in status planned."""
    return DomainBaseline(
        code=code,
        name=name,
        revision=0,
        archived=False,
        timezone="",
        sample_rate=0.0,
        drift=0.0,
        feature_name="",
        status=DomainBaselineStatus.PLANNED,
    )


class DomainBaselineRule(Protocol):
    """A rule a domain baseline must pass. Check returns its problems, or none."""

    def check(self, item: DomainBaseline) -> list[str]: ...


@dataclass
class DomainBaselineDriftRangeRule:
    min: float
    max: float

    def check(self, item: DomainBaseline) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class DomainBaselineRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DomainBaseline) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class DomainBaselineRequiredNameRule:
    message: str

    def check(self, item: DomainBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainBaselineNameLengthRule:
    max_length: int

    def check(self, item: DomainBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainBaselineCodePrefixRule:
    prefix: str

    def check(self, item: DomainBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainBaselineSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DomainBaseline) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class DomainBaselineValidator:
    """Runs every rule of a domain baseline."""

    rules: list[DomainBaselineRule]

    def validate(self, item: DomainBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_baseline_validator() -> DomainBaselineValidator:
    return DomainBaselineValidator(
        rules=[DomainBaselineDriftRangeRule(min=9.9, max=690.9), DomainBaselineRevisionRangeRule(min=32, max=255), DomainBaselineRequiredNameRule(message="domain baseline needs an entry"), DomainBaselineNameLengthRule(max_length=255), DomainBaselineCodePrefixRule(prefix="X"), DomainBaselineSampleRateRangeRule(min=4.1, max=4601.6)],
    )


class DomainBaselineStore(Protocol):
    """Keeps domain baselines by code."""

    def find(self, code: str) -> DomainBaseline | None: ...

    def save(self, item: DomainBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainBaseline]: ...


@dataclass
class MemoryDomainBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainBaseline]
    order: list[str]

    def find(self, code: str) -> DomainBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainBaseline) -> None:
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

    def list(self) -> list[DomainBaseline]:
        out: list[DomainBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_baseline_store() -> DomainBaselineStore:
    return MemoryDomainBaselineStore(items={}, order=[])


@dataclass
class CachedDomainBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainBaselineStore
    entries: dict[str, DomainBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainBaseline]:
        return self.inner.list()


def new_cached_domain_baseline_store(
    inner: MemoryDomainBaselineStore,
    ttl: int,
    clock: Clock,
) -> DomainBaselineStore:
    return CachedDomainBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainBaselineQuery:
    """Selects domain baselines. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainBaseline]) -> list[DomainBaseline]:
        matched: list[DomainBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_baselines(store: DomainBaselineStore, query: DomainBaselineQuery) -> list[DomainBaseline]:
    return query.apply(store.list())


@dataclass
class DomainBaselineView:
    """How screens and exports show a domain baseline."""

    code: str
    name_text: str
    revision: str
    archived_text: str
    timezone: str
    sample_rate: str
    drift: str
    feature_name: str
    status_label: str


def to_domain_baseline_view(item: DomainBaseline) -> DomainBaselineView:
    return DomainBaselineView(
        code=item.code,
        name_text=truncate(item.name, 120),
        revision=str(item.revision),
        archived_text=f"{item.archived}",
        timezone=truncate(item.timezone, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        drift=format(item.drift, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_domain_baseline_views(items: list[DomainBaseline]) -> list[DomainBaselineView]:
    views: list[DomainBaselineView] = []
    for item in items:
        views.append(to_domain_baseline_view(item))
    return views


def sum_domain_baseline_view(view: DomainBaselineView) -> float:
    parsed_revision = int(view.revision)
    parsed_sample_rate = float(view.sample_rate)
    parsed_drift = float(view.drift)
    return float(parsed_revision) + parsed_sample_rate + parsed_drift


@dataclass
class DomainBaselineManager:
    """Moves domain baselines through their life cycle and keeps a journal of what it did."""

    store: DomainBaselineStore
    validator: DomainBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainBaselineStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainBaselineStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_domain_baseline_manager(store: DomainBaselineStore, clock: Clock) -> DomainBaselineManager:
    return DomainBaselineManager(
        store=store,
        validator=default_domain_baseline_validator(),
        clock=clock,
        journal=[],
    )


def domain_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39366.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39366.0:
            break
        spent += amount
        accepted += 1
    return accepted


def domain_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def domain_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_domain_baseline_code(code: str) -> str:
    """Puts a domain baseline code in its canonical DB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DB-"):
        return clean
    return f"DB-{clean.replace(' ', '-')}"


def summarize_domain_profiles_for_baseline(items: list[DomainProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_domain_baselines_from_profile(items: list[DomainProfile]) -> list[DomainBaseline]:
    out: list[DomainBaseline] = []
    for item in items:
        derived = new_domain_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_domain_baseline(item: DomainBaseline) -> float:
    return domain_audit_weight(8, True)
