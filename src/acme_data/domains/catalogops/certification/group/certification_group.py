"""Certification groups: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.review.default_domain_summary import normalize_default_domain_summary_code
from acme_data.domains.catalogops.domain.review.domain_allocation import DomainAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationGroupStatus(StrEnum):
    """Where a certification group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationGroup:
    """A certification group. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    visible: bool
    phone: str
    window_days: int
    priority: int
    status: CertificationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationGroupStatus) -> bool:
        match self.status:
            case CertificationGroupStatus.PLANNED:
                return next_ == CertificationGroupStatus.IN_PROGRESS or next_ == CertificationGroupStatus.COMPLETED
            case CertificationGroupStatus.SCHEDULED:
                match next_:
                    case CertificationGroupStatus.IN_PROGRESS:
                        return True
                return False
            case CertificationGroupStatus.IN_PROGRESS:
                return next_ == CertificationGroupStatus.COMPLETED
            case CertificationGroupStatus.COMPLETED:
                match next_:
                    case CertificationGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.priority) - self.ratio, 2)

    def copy(self) -> CertificationGroup:
        return CertificationGroup(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            visible=self.visible,
            phone=self.phone,
            window_days=self.window_days,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_group(code: str, name: str) -> CertificationGroup:
    """Starts a certification group in status planned."""
    return CertificationGroup(
        code=code,
        name=name,
        ratio=0.0,
        visible=False,
        phone="",
        window_days=0,
        priority=0,
        status=CertificationGroupStatus.PLANNED,
    )


class CertificationGroupRule(Protocol):
    """A rule a certification group must pass. Check returns its problems, or none."""

    def check(self, item: CertificationGroup) -> list[str]: ...


@dataclass
class CertificationGroupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: CertificationGroup) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class CertificationGroupRequiredNameRule:
    message: str

    def check(self, item: CertificationGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationGroupWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CertificationGroup) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class CertificationGroupValidator:
    """Runs every rule of a certification group."""

    rules: list[CertificationGroupRule]

    def validate(self, item: CertificationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_group_validator() -> CertificationGroupValidator:
    return CertificationGroupValidator(
        rules=[CertificationGroupPriorityRangeRule(min=255, max=255), CertificationGroupRequiredNameRule(message="certification group needs an entry"), CertificationGroupWindowDaysRangeRule(min=32, max=86400)],
    )


class CertificationGroupStore(Protocol):
    """Keeps certification groups by code."""

    def find(self, code: str) -> CertificationGroup | None: ...

    def save(self, item: CertificationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationGroup]: ...


@dataclass
class MemoryCertificationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationGroup]
    order: list[str]

    def find(self, code: str) -> CertificationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationGroup) -> None:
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

    def list(self) -> list[CertificationGroup]:
        out: list[CertificationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_group_store() -> CertificationGroupStore:
    return MemoryCertificationGroupStore(items={}, order=[])


@dataclass
class CachedCertificationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationGroupStore
    entries: dict[str, CertificationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationGroup]:
        return self.inner.list()


def new_cached_certification_group_store(
    inner: MemoryCertificationGroupStore,
    ttl: int,
    clock: Clock,
) -> CertificationGroupStore:
    return CachedCertificationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationGroupQuery:
    """Selects certification groups. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationGroup]) -> list[CertificationGroup]:
        matched: list[CertificationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_groups(
    store: CertificationGroupStore,
    query: CertificationGroupQuery,
) -> list[CertificationGroup]:
    return query.apply(store.list())


@dataclass
class CertificationGroupView:
    """How screens and exports show a certification group."""

    code_text: str
    name: str
    ratio: str
    visible: str
    phone_text: str
    window_days: str
    priority_text: str
    status_label: str


def to_certification_group_view(item: CertificationGroup) -> CertificationGroupView:
    return CertificationGroupView(
        code_text=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        visible=f"{item.visible}",
        phone_text=item.phone,
        window_days=str(item.window_days),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_certification_group_views(items: list[CertificationGroup]) -> list[CertificationGroupView]:
    views: list[CertificationGroupView] = []
    for item in items:
        views.append(to_certification_group_view(item))
    return views


def sum_certification_group_view(view: CertificationGroupView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_window_days = int(view.window_days)
    parsed_priority = int(view.priority_text)
    return parsed_ratio + float(parsed_window_days) + float(parsed_priority)


@dataclass
class CertificationGroupReport:
    """Totals of certification groups by name."""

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


def build_certification_group_report(
    title: str,
    items: list[CertificationGroup],
    clock: Clock,
) -> CertificationGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return CertificationGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationGroupCoordinator:
    """Moves certification groups through their life cycle and keeps a journal of what it did."""

    store: CertificationGroupStore
    validator: CertificationGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification group {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_certification_group_coordinator(
    store: CertificationGroupStore,
    clock: Clock,
) -> CertificationGroupCoordinator:
    return CertificationGroupCoordinator(
        store=store,
        validator=default_certification_group_validator(),
        clock=clock,
        journal=[],
    )


def classify_certification_group(score: float) -> str:
    """Names the band a certification group score falls in."""
    if score < 16.1:
        return "elevated"
    if score < 19.0:
        return "high"
    if score < 35.5:
        return "watch"
    return "critical"


def certification_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_certification_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def certification_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_domain_allocations_for_group(items: list[DomainAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_certification_groups_from_allocation(items: list[DomainAllocation]) -> list[CertificationGroup]:
    out: list[CertificationGroup] = []
    for item in items:
        derived = new_certification_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_certification_group_extra(item: CertificationGroup) -> str:
    return normalize_default_domain_summary_code(item.code)
