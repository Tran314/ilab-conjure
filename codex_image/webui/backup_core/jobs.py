"""Disk-capacity preflight for backup jobs.

Both backup domains reserve free space before accepting uploads or starting an
export pack. The two historical reserve formulas are externally observable
(different rejection thresholds), so they are parameterized rather than
unified — see the batch-2 divergence report.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Callable


def preflight_capacity(
    disk_usage: Callable[[Path], object],
    path: Path,
    *,
    required_bytes: int,
    min_free_bytes: int,
    free_ratio: float,
    unavailable_code: str,
    insufficient_code: str,
    reserve_relative_to_total: bool,
    disk_usage_oserror_unavailable: bool,
) -> None:
    """Reject when free space cannot cover ``required_bytes`` plus reserve.

    ``reserve_relative_to_total`` selects the two historical reserve formulas:
    True → reserve is a fraction of total filesystem size (history); False →
    a fraction of the required bytes themselves (user-config).
    ``disk_usage_oserror_unavailable`` selects whether an OSError raised by the
    disk-usage probe itself is converted to ``unavailable_code`` (user-config)
    or propagates unchanged (history) — both externally observable.
    """
    try:
        usage = disk_usage(path)
    except OSError:
        if disk_usage_oserror_unavailable:
            raise ValueError(unavailable_code) from None
        raise
    try:
        total = int(getattr(usage, "total"))
        free = int(getattr(usage, "free"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(unavailable_code) from exc
    if reserve_relative_to_total:
        reserve = max(min_free_bytes, int(total * free_ratio))
        if free - required_bytes < reserve:
            raise ValueError(insufficient_code)
    else:
        reserve = max(min_free_bytes, math.ceil(required_bytes * free_ratio))
        if free < required_bytes + reserve:
            raise ValueError(insufficient_code)


__all__ = ("preflight_capacity",)
