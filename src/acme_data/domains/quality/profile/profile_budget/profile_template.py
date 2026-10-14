"""Profile templates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileTemplateStatus(StrEnum):
    """Where a profile template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ProfileTemplate:
    """The record of a profile template and its current status."""

    code: str
    label: str
    active: bool
    grace_days: int
    title: str
    currency: str
    bytes_scanned: int
    status: ProfileTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ProfileTemplateStatus) -> bool:
        match self.status:
            case ProfileTemplateStatus.PLANNED:
                return next_ == ProfileTemplateStatus.SCHEDULED or next_ == ProfileTemplateStatus.COMPLETED
            case ProfileTemplateStatus.SCHEDULED:
                match next_:
                    case ProfileTemplateStatus.COMPLETED:
                        return True
                return False
            case ProfileTemplateStatus.IN_PROGRESS:
                return next_ == ProfileTemplateStatus.COMPLETED or next_ == ProfileTemplateStatus.CANCELLED
            case ProfileTemplateStatus.COMPLETED:
                return next_ == ProfileTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: ProfileTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'profile template'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.bytes_scanned) + float(self.grace_days), 2)

    def copy(self) -> ProfileTemplate:
        return ProfileTemplate(
            code=self.code,
            label=self.label,
            active=self.active,
            grace_days=self.grace_days,
            title=self.title,
            currency=self.currency,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_template(code: str, label: str) -> ProfileTemplate:
    """Starts a profile template in status planned."""
    return ProfileTemplate(
        code=code,
        label=label,
        active=False,
        grace_days=0,
        title="",
        currency="",
        bytes_scanned=0,
        status=ProfileTemplateStatus.PLANNED,
    )


class ProfileTemplateRule(Protocol):
    """A rule a profile template must pass. Check returns its problems, or none."""

    def check(self, item: ProfileTemplate) -> list[str]: ...


@dataclass
class ProfileTemplateActiveGuardRule:
    limit: int

    def check(self, item: ProfileTemplate) -> list[str]:
        if item.active and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while active"]
        return []


@dataclass
class ProfileTemplateCurrencyLengthRule:
    max_length: int

    def check(self, item: ProfileTemplate) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileTemplateRequiredTitleRule:
    message: str

    def check(self, item: ProfileTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileTemplateTitleLengthRule:
    max_length: int

    def check(self, item: ProfileTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileTemplateValidator:
    """Runs every rule of a profile template."""

    rules: list[ProfileTemplateRule]

    def validate(self, item: ProfileTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_template_validator() -> ProfileTemplateValidator:
    return ProfileTemplateValidator(
        rules=[ProfileTemplateActiveGuardRule(limit=255), ProfileTemplateCurrencyLengthRule(max_length=64), ProfileTemplateRequiredTitleRule(message="profile template needs this field"), ProfileTemplateTitleLengthRule(max_length=1000)],
    )


class ProfileTemplateStore(Protocol):
    """Keeps profile templates by code."""

    def find(self, code: str) -> ProfileTemplate | None: ...

    def save(self, item: ProfileTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileTemplate]: ...


@dataclass
class MemoryProfileTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileTemplate]
    order: list[str]

    def find(self, code: str) -> ProfileTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileTemplate) -> None:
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

    def list(self) -> list[ProfileTemplate]:
        out: list[ProfileTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_template_store() -> ProfileTemplateStore:
    return MemoryProfileTemplateStore(items={}, order=[])


@dataclass
class CachedProfileTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileTemplateStore
    entries: dict[str, ProfileTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileTemplate]:
        return self.inner.list()


def new_cached_profile_template_store(
    inner: MemoryProfileTemplateStore,
    ttl: int,
    clock: Clock,
) -> ProfileTemplateStore:
    return CachedProfileTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileTemplateQuery:
    """Selects profile templates. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileTemplate]) -> list[ProfileTemplate]:
        matched: list[ProfileTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_templates(store: ProfileTemplateStore, query: ProfileTemplateQuery) -> list[ProfileTemplate]:
    return query.apply(store.list())


@dataclass
class ProfileTemplateView:
    """How screens and exports show a profile template."""

    code: str
    label: str
    active: str
    grace_days: str
    title: str
    currency: str
    bytes_scanned: str
    status_label: str


def to_profile_template_view(item: ProfileTemplate) -> ProfileTemplateView:
    return ProfileTemplateView(
        code=item.code,
        label=truncate(item.label, 40),
        active=f"{item.active}",
        grace_days=str(item.grace_days),
        title=item.title,
        currency=item.currency,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_profile_template_views(items: list[ProfileTemplate]) -> list[ProfileTemplateView]:
    views: list[ProfileTemplateView] = []
    for item in items:
        views.append(to_profile_template_view(item))
    return views


def sum_profile_template_view(view: ProfileTemplateView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_grace_days) + float(parsed_bytes_scanned)


@dataclass
class ProfileTemplateReport:
    """Totals of profile templates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_profile_template_report(title: str, items: list[ProfileTemplate], clock: Clock) -> ProfileTemplateReport:
    groups: dict[str, list[ProfileTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ProfileTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileTemplateService:
    """Moves profile templates through their life cycle and keeps a journal of what it did."""

    store: ProfileTemplateStore
    validator: ProfileTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_profile_template_service(store: ProfileTemplateStore, clock: Clock) -> ProfileTemplateService:
    return ProfileTemplateService(
        store=store,
        validator=default_profile_template_validator(),
        clock=clock,
        journal=[],
    )


def normalize_profile_template_code(code: str) -> str:
    """Puts a profile template code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"


def profile_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_profile_template(score: float) -> str:
    """Names the band a profile template score falls in."""
    if score < 55.0:
        return "ok"
    if score < 97.2:
        return "critical"
    return "elevated"
