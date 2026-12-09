"""Collect non-fatal import failures so they can be reported instead of silently dropped."""

from __future__ import annotations

from collections import Counter
from typing import List, Optional, Tuple


class IssueLog:
    """Ordered list of (what failed, error text), with a per-category count."""

    def __init__(self) -> None:
        self.entries: List[Tuple[str, str, str]] = []  # (category, object, error)
        self.counts: Counter = Counter()

    def add(self, category: str, what: str, ex: BaseException) -> None:
        self.entries.append((category, what, f"{type(ex).__name__}: {ex}"))
        self.counts[category] += 1

    def __len__(self) -> int:
        return len(self.entries)

    def summary(self) -> str:
        """Short one-line breakdown, e.g. '3 textures, 1 static mesh'."""
        return ", ".join(f"{n} {cat}" for cat, n in self.counts.most_common())

    def print_report(self, header: str, limit: int = 200) -> None:
        if not self.entries:
            return
        print(f"[ME3] {header}: {len(self.entries)} item(s) failed ({self.summary()})")
        for cat, what, err in self.entries[:limit]:
            print(f"[ME3]   {cat}: {what}: {err}")
        if len(self.entries) > limit:
            print(f"[ME3]   ... and {len(self.entries) - limit} more")


def note_issue(owner: object, category: str, what: str, ex: BaseException) -> None:
    """Record a failure on owner.issues (an AssetResolver), or print it if nothing collects."""
    log: Optional[IssueLog] = getattr(owner, "issues", None) if owner is not None else None
    if log is not None:
        log.add(category, what, ex)
    else:
        print(f"[ME3] {category} failed: {what}: {type(ex).__name__}: {ex}")
