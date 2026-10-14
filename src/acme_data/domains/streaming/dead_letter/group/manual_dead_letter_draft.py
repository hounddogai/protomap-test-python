"""Manual dead letter drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualDeadLetterDraftStatus(StrEnum):
    """Where a manual dead letter draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualDeadLetterDraft:
    """A manual dead letter draft. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    column: str
    priority: int
    notes: str
    revision: int
    country: str
    status: ManualDeadLetterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterDraftStatus) -> bool:
        match self.status:
            case ManualDeadLetterDraftStatus.NEW:
                match next_:
                    case ManualDeadLetterDraftStatus.QUEUED:
                        return True
                return False
            case ManualDeadLetterDraftStatus.QUEUED:
                match next_:
                    case ManualDeadLetterDraftStatus.RUNNING | ManualDeadLetterDraftStatus.FAILED:
                        return True
                return False
            case ManualDeadLetterDraftStatus.RUNNING:
                match next_:
                    case ManualDeadLetterDraftStatus.DONE | ManualDeadLetterDraftStatus.FAILED:
                        return True
                return False
            case ManualDeadLetterDraftStatus.DONE:
                return next_ == ManualDeadLetterDraftStatus.FAILED
        return False

    def move_to(self, next_: ManualDeadLetterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.revision) + float(self.priority), 2)

    def copy(self) -> ManualDeadLetterDraft:
        return ManualDeadLetterDraft(
            code=self.code,
            label=self.label,
            score=self.score,
            column=self.column,
            priority=self.priority,
            notes=self.notes,
            revision=self.revision,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_dead_letter_draft(code: str, label: str) -> ManualDeadLetterDraft:
    """Starts a manual dead letter draft in status new."""
    return ManualDeadLetterDraft(
        code=code,
        label=label,
        score=0.0,
        column="",
        priority=0,
        notes="",
        revision=0,
        country="",
        status=ManualDeadLetterDraftStatus.NEW,
    )


class ManualDeadLetterDraftRule(Protocol):
    """A rule a manual dead letter draft must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeadLetterDraft) -> list[str]: ...


@dataclass
class ManualDeadLetterDraftRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeadLetterDraft) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualDeadLetterDraftRequiredColumnRule:
    message: str

    def check(self, item: ManualDeadLetterDraft) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeadLetterDraftRequiredCodeRule:
    message: str

    def check(self, item: ManualDeadLetterDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeadLetterDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualDeadLetterDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ManualDeadLetterDraftLabelLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterDraftValidator:
    """Runs every rule of a manual dead letter draft."""

    rules: list[ManualDeadLetterDraftRule]

    def validate(self, item: ManualDeadLetterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeadLetterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeadLetterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dead_letter_draft_validator() -> ManualDeadLetterDraftValidator:
    return ManualDeadLetterDraftValidator(
        rules=[ManualDeadLetterDraftRevisionRangeRule(min=80, max=3600), ManualDeadLetterDraftRequiredColumnRule(message="manual dead letter draft needs this field"), ManualDeadLetterDraftRequiredCodeRule(message="manual dead letter draft needs this field"), ManualDeadLetterDraftAllowedCodeRule(allowed=["strict"]), ManualDeadLetterDraftLabelLengthRule(max_length=255)],
    )


class ManualDeadLetterDraftStore(Protocol):
    """Keeps manual dead letter drafts by code."""

    def find(self, code: str) -> ManualDeadLetterDraft | None: ...

    def save(self, item: ManualDeadLetterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeadLetterDraft]: ...


@dataclass
class MemoryManualDeadLetterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeadLetterDraft]
    order: list[str]

    def find(self, code: str) -> ManualDeadLetterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeadLetterDraft) -> None:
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

    def list(self) -> list[ManualDeadLetterDraft]:
        out: list[ManualDeadLetterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dead_letter_draft_store() -> ManualDeadLetterDraftStore:
    return MemoryManualDeadLetterDraftStore(items={}, order=[])


@dataclass
class CachedManualDeadLetterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeadLetterDraftStore
    entries: dict[str, ManualDeadLetterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeadLetterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeadLetterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeadLetterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeadLetterDraft]:
        return self.inner.list()


def new_cached_manual_dead_letter_draft_store(
    inner: MemoryManualDeadLetterDraftStore,
    ttl: int,
    clock: Clock,
) -> ManualDeadLetterDraftStore:
    return CachedManualDeadLetterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeadLetterDraftQuery:
    """Selects manual dead letter drafts. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeadLetterDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeadLetterDraft]) -> list[ManualDeadLetterDraft]:
        matched: list[ManualDeadLetterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dead_letter_drafts(
    store: ManualDeadLetterDraftStore,
    query: ManualDeadLetterDraftQuery,
) -> list[ManualDeadLetterDraft]:
    return query.apply(store.list())


class ManualDeadLetterDraftStep(Protocol):
    """One step of the manual dead letter draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float: ...


@dataclass
class FlaggedManualDeadLetterDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualDeadLetterDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualDeadLetterDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualDeadLetterDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryManualDeadLetterDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualDeadLetterDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDeadLetterDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualDeadLetterDraftEngine:
    """Runs the manual dead letter draft steps in order and keeps a trace of each."""

    steps: list[ManualDeadLetterDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualDeadLetterDraft) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeadLetterDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_dead_letter_draft_engine(flags: Registry) -> ManualDeadLetterDraftEngine:
    return ManualDeadLetterDraftEngine(
        steps=[FlaggedManualDeadLetterDraftAdjuster(flags=flags, flag="manual-dead-letter-draft-batched", percent=-3.1), TieredManualDeadLetterDraftAdjuster(bounds=[2100.0, 3145.0, 3392.0, 8611.0], rates=[0.99, 0.92, 0.9, 1.0]), MinimumManualDeadLetterDraftAdjuster(minimum=41.5), PercentManualDeadLetterDraftAdjuster(percent=-13.0), CountryManualDeadLetterDraftAdjuster(factors={"east": 1.36, "retail": 0.82, "online": 0.96}), RoundingManualDeadLetterDraftAdjuster(step=0.25)],
        trace=[],
        floor=2.7,
        ceiling=14335.1,
    )


@dataclass
class ManualDeadLetterDraftView:
    """How screens and exports show a manual dead letter draft."""

    code: str
    label: str
    score: str
    column_text: str
    priority: str
    notes_text: str
    revision: str
    country_text: str
    status_label: str


def to_manual_dead_letter_draft_view(item: ManualDeadLetterDraft) -> ManualDeadLetterDraftView:
    return ManualDeadLetterDraftView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 80),
        score=format(item.score, ".2f"),
        column_text=item.column,
        priority=str(item.priority),
        notes_text=item.notes,
        revision=str(item.revision),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_manual_dead_letter_draft_views(items: list[ManualDeadLetterDraft]) -> list[ManualDeadLetterDraftView]:
    views: list[ManualDeadLetterDraftView] = []
    for item in items:
        views.append(to_manual_dead_letter_draft_view(item))
    return views


def sum_manual_dead_letter_draft_view(view: ManualDeadLetterDraftView) -> float:
    parsed_score = float(view.score)
    parsed_priority = int(view.priority)
    parsed_revision = int(view.revision)
    return parsed_score + float(parsed_priority) + float(parsed_revision)


@dataclass
class ManualDeadLetterDraftReport:
    """Totals of manual dead letter drafts by country."""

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


def build_manual_dead_letter_draft_report(
    title: str,
    items: list[ManualDeadLetterDraft],
    clock: Clock,
) -> ManualDeadLetterDraftReport:
    groups: dict[str, list[ManualDeadLetterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualDeadLetterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ManualDeadLetterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualDeadLetterDraftWorkflow:
    """Moves manual dead letter drafts through their life cycle and keeps a journal of what it did."""

    store: ManualDeadLetterDraftStore
    validator: ManualDeadLetterDraftValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeadLetterDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeadLetterDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeadLetterDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_manual_dead_letter_draft_workflow(
    store: ManualDeadLetterDraftStore,
    clock: Clock,
    flags: Registry,
) -> ManualDeadLetterDraftWorkflow:
    return ManualDeadLetterDraftWorkflow(
        store=store,
        validator=default_manual_dead_letter_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_dead_letter_draft_engine(flags),
    )


def manual_dead_letter_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_dead_letter_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_dead_letter_draft_code(code: str) -> str:
    """Puts a manual dead letter draft code in its canonical MDLD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDLD-"):
        return clean
    return f"MDLD-{clean.replace(' ', '-')}"


def probe_manual_dead_letter_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-dead-letter-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
