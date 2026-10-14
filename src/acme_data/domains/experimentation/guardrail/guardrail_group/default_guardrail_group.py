"""Default guardrail groups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultGuardrailGroupStatus(StrEnum):
    """Where a default guardrail group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultGuardrailGroup:
    """A default guardrail group. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    summary: str
    source: str
    phone: str
    attempts: int
    reviewer: str
    currency: str
    threshold: float
    contact_email: str
    status: DefaultGuardrailGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultGuardrailGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultGuardrailGroupStatus) -> bool:
        match self.status:
            case DefaultGuardrailGroupStatus.NEW:
                match next_:
                    case DefaultGuardrailGroupStatus.QUEUED | DefaultGuardrailGroupStatus.RUNNING:
                        return True
                return False
            case DefaultGuardrailGroupStatus.QUEUED:
                return next_ == DefaultGuardrailGroupStatus.DONE
            case DefaultGuardrailGroupStatus.RUNNING:
                match next_:
                    case DefaultGuardrailGroupStatus.DONE | DefaultGuardrailGroupStatus.FAILED:
                        return True
                return False
            case DefaultGuardrailGroupStatus.DONE:
                return next_ == DefaultGuardrailGroupStatus.FAILED
        return False

    def move_to(self, next_: DefaultGuardrailGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default guardrail group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.threshold * float(self.attempts), 2)

    def copy(self) -> DefaultGuardrailGroup:
        return DefaultGuardrailGroup(
            code=self.code,
            name=self.name,
            description=self.description,
            summary=self.summary,
            source=self.source,
            phone=self.phone,
            attempts=self.attempts,
            reviewer=self.reviewer,
            currency=self.currency,
            threshold=self.threshold,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_guardrail_group(code: str, name: str) -> DefaultGuardrailGroup:
    """Starts a default guardrail group in status new."""
    return DefaultGuardrailGroup(
        code=code,
        name=name,
        description="",
        summary="",
        source="",
        phone="",
        attempts=0,
        reviewer="",
        currency="",
        threshold=0.0,
        contact_email="",
        status=DefaultGuardrailGroupStatus.NEW,
    )


class DefaultGuardrailGroupRule(Protocol):
    """A rule a default guardrail group must pass. Check returns its problems, or none."""

    def check(self, item: DefaultGuardrailGroup) -> list[str]: ...


@dataclass
class DefaultGuardrailGroupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultGuardrailGroup) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class DefaultGuardrailGroupDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultGuardrailGroup) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultGuardrailGroupRequiredCodeRule:
    message: str

    def check(self, item: DefaultGuardrailGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultGuardrailGroupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultGuardrailGroup) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class DefaultGuardrailGroupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultGuardrailGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultGuardrailGroupSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultGuardrailGroup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultGuardrailGroupValidator:
    """Runs every rule of a default guardrail group."""

    rules: list[DefaultGuardrailGroupRule]

    def validate(self, item: DefaultGuardrailGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultGuardrailGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultGuardrailGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_guardrail_group_validator() -> DefaultGuardrailGroupValidator:
    return DefaultGuardrailGroupValidator(
        rules=[DefaultGuardrailGroupThresholdRangeRule(min=6.0, max=2543.1), DefaultGuardrailGroupDescriptionLengthRule(max_length=3600), DefaultGuardrailGroupRequiredCodeRule(message="default guardrail group needs this field"), DefaultGuardrailGroupAttemptsRangeRule(min=80, max=255), DefaultGuardrailGroupCodeLengthRule(max_length=120), DefaultGuardrailGroupSummaryLengthRule(max_length=1000)],
    )


class DefaultGuardrailGroupStore(Protocol):
    """Keeps default guardrail groups by code."""

    def find(self, code: str) -> DefaultGuardrailGroup | None: ...

    def save(self, item: DefaultGuardrailGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultGuardrailGroup]: ...


@dataclass
class MemoryDefaultGuardrailGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultGuardrailGroup]
    order: list[str]

    def find(self, code: str) -> DefaultGuardrailGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultGuardrailGroup) -> None:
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

    def list(self) -> list[DefaultGuardrailGroup]:
        out: list[DefaultGuardrailGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_guardrail_group_store() -> DefaultGuardrailGroupStore:
    return MemoryDefaultGuardrailGroupStore(items={}, order=[])


@dataclass
class CachedDefaultGuardrailGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultGuardrailGroupStore
    entries: dict[str, DefaultGuardrailGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultGuardrailGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultGuardrailGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultGuardrailGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultGuardrailGroup]:
        return self.inner.list()


def new_cached_default_guardrail_group_store(
    inner: MemoryDefaultGuardrailGroupStore,
    ttl: int,
    clock: Clock,
) -> DefaultGuardrailGroupStore:
    return CachedDefaultGuardrailGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultGuardrailGroupQuery:
    """Selects default guardrail groups. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultGuardrailGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultGuardrailGroup]) -> list[DefaultGuardrailGroup]:
        matched: list[DefaultGuardrailGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_guardrail_groups(
    store: DefaultGuardrailGroupStore,
    query: DefaultGuardrailGroupQuery,
) -> list[DefaultGuardrailGroup]:
    return query.apply(store.list())


@dataclass
class DefaultGuardrailGroupView:
    """How screens and exports show a default guardrail group."""

    code: str
    name_text: str
    description_text: str
    summary: str
    source: str
    phone_text: str
    attempts: str
    reviewer: str
    currency: str
    threshold: str
    contact_email: str
    status_label: str


def to_default_guardrail_group_view(item: DefaultGuardrailGroup) -> DefaultGuardrailGroupView:
    return DefaultGuardrailGroupView(
        code=item.code,
        name_text=item.name,
        description_text=item.description,
        summary=item.summary,
        source=item.source,
        phone_text=truncate(item.phone, 80),
        attempts=str(item.attempts),
        reviewer=item.reviewer,
        currency=truncate(item.currency, 80),
        threshold=format(item.threshold, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_default_guardrail_group_views(items: list[DefaultGuardrailGroup]) -> list[DefaultGuardrailGroupView]:
    views: list[DefaultGuardrailGroupView] = []
    for item in items:
        views.append(to_default_guardrail_group_view(item))
    return views


def sum_default_guardrail_group_view(view: DefaultGuardrailGroupView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold)
    return float(parsed_attempts) + parsed_threshold


@dataclass
class DefaultGuardrailGroupReport:
    """Totals of default guardrail groups by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_guardrail_group_report(
    title: str,
    items: list[DefaultGuardrailGroup],
    clock: Clock,
) -> DefaultGuardrailGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultGuardrailGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultGuardrailGroupCoordinator:
    """Moves default guardrail groups through their life cycle and keeps a journal of what it did."""

    store: DefaultGuardrailGroupStore
    validator: DefaultGuardrailGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default guardrail group {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultGuardrailGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default guardrail group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultGuardrailGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_default_guardrail_group_coordinator(
    store: DefaultGuardrailGroupStore,
    clock: Clock,
) -> DefaultGuardrailGroupCoordinator:
    return DefaultGuardrailGroupCoordinator(
        store=store,
        validator=default_default_guardrail_group_validator(),
        clock=clock,
        journal=[],
    )


def classify_default_guardrail_group(score: float) -> str:
    """Names the band a default guardrail group score falls in."""
    if score < 11.3:
        return "watch"
    if score < 47.2:
        return "elevated"
    if score < 80.5:
        return "ok"
    if score < 86.3:
        return "low"
    return "minimal"


def probe_default_guardrail_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-guardrail-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_guardrail_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_guardrail_group_code(code: str) -> str:
    """Puts a default guardrail group code in its canonical DGG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DGG-"):
        return clean
    return f"DGG-{clean.replace(' ', '-')}"
