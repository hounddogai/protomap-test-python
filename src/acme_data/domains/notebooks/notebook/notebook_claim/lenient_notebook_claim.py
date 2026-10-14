"""Lenient notebook claims: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientNotebookClaimStatus(StrEnum):
    """Where a lenient notebook claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientNotebookClaim:
    """A lenient notebook claim. Its code is unique within a tenant."""

    code: str
    label: str
    ceiling: float
    margin: float
    job_id: str
    status: LenientNotebookClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientNotebookClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientNotebookClaimStatus) -> bool:
        match self.status:
            case LenientNotebookClaimStatus.PLANNED:
                match next_:
                    case LenientNotebookClaimStatus.IN_PROGRESS:
                        return True
                return False
            case LenientNotebookClaimStatus.SCHEDULED:
                match next_:
                    case LenientNotebookClaimStatus.IN_PROGRESS | LenientNotebookClaimStatus.COMPLETED:
                        return True
                return False
            case LenientNotebookClaimStatus.IN_PROGRESS:
                match next_:
                    case LenientNotebookClaimStatus.COMPLETED:
                        return True
                return False
            case LenientNotebookClaimStatus.COMPLETED:
                return next_ == LenientNotebookClaimStatus.CANCELLED
        return False

    def move_to(self, next_: LenientNotebookClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient notebook claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(self.ceiling * self.margin, 2)

    def copy(self) -> LenientNotebookClaim:
        return LenientNotebookClaim(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            margin=self.margin,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_notebook_claim(code: str, label: str) -> LenientNotebookClaim:
    """Starts a lenient notebook claim in status planned."""
    return LenientNotebookClaim(
        code=code,
        label=label,
        ceiling=0.0,
        margin=0.0,
        job_id="",
        status=LenientNotebookClaimStatus.PLANNED,
    )


class LenientNotebookClaimRule(Protocol):
    """A rule a lenient notebook claim must pass. Check returns its problems, or none."""

    def check(self, item: LenientNotebookClaim) -> list[str]: ...


@dataclass
class LenientNotebookClaimRequiredJobIdRule:
    message: str

    def check(self, item: LenientNotebookClaim) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookClaimLabelLengthRule:
    max_length: int

    def check(self, item: LenientNotebookClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientNotebookClaimAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: LenientNotebookClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is too long"]
        return []


@dataclass
class LenientNotebookClaimCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LenientNotebookClaim) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class LenientNotebookClaimRequiredLabelRule:
    message: str

    def check(self, item: LenientNotebookClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookClaimCodePrefixRule:
    prefix: str

    def check(self, item: LenientNotebookClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientNotebookClaimValidator:
    """Runs every rule of a lenient notebook claim."""

    rules: list[LenientNotebookClaimRule]

    def validate(self, item: LenientNotebookClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientNotebookClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientNotebookClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_notebook_claim_validator() -> LenientNotebookClaimValidator:
    return LenientNotebookClaimValidator(
        rules=[LenientNotebookClaimRequiredJobIdRule(message="lenient notebook claim needs a value"), LenientNotebookClaimLabelLengthRule(max_length=64), LenientNotebookClaimAllowedJobIdRule(allowed=["primary", "legacy"]), LenientNotebookClaimCeilingRangeRule(min=1.6, max=4761.6), LenientNotebookClaimRequiredLabelRule(message="lenient notebook claim needs this field"), LenientNotebookClaimCodePrefixRule(prefix="REF")],
    )


class LenientNotebookClaimStore(Protocol):
    """Keeps lenient notebook claims by code."""

    def find(self, code: str) -> LenientNotebookClaim | None: ...

    def save(self, item: LenientNotebookClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientNotebookClaim]: ...


@dataclass
class MemoryLenientNotebookClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientNotebookClaim]
    order: list[str]

    def find(self, code: str) -> LenientNotebookClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientNotebookClaim) -> None:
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

    def list(self) -> list[LenientNotebookClaim]:
        out: list[LenientNotebookClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_notebook_claim_store() -> LenientNotebookClaimStore:
    return MemoryLenientNotebookClaimStore(items={}, order=[])


@dataclass
class CachedLenientNotebookClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientNotebookClaimStore
    entries: dict[str, LenientNotebookClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientNotebookClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientNotebookClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientNotebookClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientNotebookClaim]:
        return self.inner.list()


def new_cached_lenient_notebook_claim_store(
    inner: MemoryLenientNotebookClaimStore,
    ttl: int,
    clock: Clock,
) -> LenientNotebookClaimStore:
    return CachedLenientNotebookClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientNotebookClaimQuery:
    """Selects lenient notebook claims. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientNotebookClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientNotebookClaim]) -> list[LenientNotebookClaim]:
        matched: list[LenientNotebookClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_notebook_claims(
    store: LenientNotebookClaimStore,
    query: LenientNotebookClaimQuery,
) -> list[LenientNotebookClaim]:
    return query.apply(store.list())


class LenientNotebookClaimModifier(Protocol):
    """One step of the lenient notebook claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientNotebookClaim, value: float) -> float: ...


@dataclass
class PercentLenientNotebookClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientNotebookClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientNotebookClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientNotebookClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientNotebookClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientNotebookClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelLenientNotebookClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientNotebookClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientNotebookClaimMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: LenientNotebookClaim, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class LenientNotebookClaimEngine:
    """Runs the lenient notebook claim steps in order and keeps a trace of each."""

    steps: list[LenientNotebookClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientNotebookClaim) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientNotebookClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_notebook_claim_engine(flags: Registry) -> LenientNotebookClaimEngine:
    return LenientNotebookClaimEngine(
        steps=[PercentLenientNotebookClaimAdjuster(percent=-7.2), TieredLenientNotebookClaimAdjuster(bounds=[1070.0, 3896.0, 6057.0], rates=[0.85, 0.91, 0.81]), FlaggedLenientNotebookClaimAdjuster(flags=flags, flag="lenient-notebook-claim-primary", percent=-5.4), LabelLenientNotebookClaimAdjuster(factors={"south": 1.05, "east": 1.29, "retail": 1.33}), LenientNotebookClaimMarginOffsetAdjuster(weight=0.84)],
        trace=[],
        floor=4.4,
        ceiling=5930.8,
    )


@dataclass
class LenientNotebookClaimReport:
    """Totals of lenient notebook claims by label."""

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


def build_lenient_notebook_claim_report(
    title: str,
    items: list[LenientNotebookClaim],
    clock: Clock,
) -> LenientNotebookClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientNotebookClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientNotebookClaimCoordinator:
    """Moves lenient notebook claims through their life cycle and keeps a journal of what it did."""

    store: LenientNotebookClaimStore
    validator: LenientNotebookClaimValidator
    clock: Clock
    journal: list[str]
    engine: LenientNotebookClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientNotebookClaimStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientNotebookClaimStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_lenient_notebook_claim_coordinator(
    store: LenientNotebookClaimStore,
    clock: Clock,
    flags: Registry,
) -> LenientNotebookClaimCoordinator:
    return LenientNotebookClaimCoordinator(
        store=store,
        validator=default_lenient_notebook_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_notebook_claim_engine(flags),
    )


def lenient_notebook_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20758.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20758.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_notebook_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_lenient_notebook_claim(score: float) -> str:
    """Names the band a lenient notebook claim score falls in."""
    if score < 8.6:
        return "medium"
    if score < 44.0:
        return "elevated"
    if score < 58.4:
        return "watch"
    return "high"


def normalize_lenient_notebook_claim_code(code: str) -> str:
    """Puts a lenient notebook claim code in its canonical LNC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LNC-"):
        return clean
    return f"LNC-{clean.replace(' ', '-')}"
