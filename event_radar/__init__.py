"""Event radar and human-approved trade tickets.

This package deliberately has no order-placement code.  It records
point-in-time events, scores whether they deserve attention, maps second-order
exposures, and produces draft tickets that still require explicit approval.
"""

__all__ = [
    "models",
    "entities",
    "scoring",
    "store",
    "ingest",
    "tickets",
    "sec",
    "earnings",
    "reactions",
    "outcomes",
    "newsflow",
    "macro",
    "exchanges",
    "prices",
    "alerts",
    "daily",
    "positioning",
    "validation",
    "universe",
]
