from __future__ import annotations

from typing import Any

from .models import Ticket, parse_dt, utcnow
from .risk_budget import load_risk_budget
from .tickets import reward_risk, size_position, validate_ticket


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def preflight_ticket(
    ticket: Ticket,
    *,
    current_price: float | None = None,
    regime: dict | None = None,
    crowded: dict | None = None,
    derivatives: dict | None = None,
    aoying: dict | None = None,
    open_tickets: list[Ticket] | None = None,
    calendar_soon: list[str] | None = None,
    equity: float | None = None,
    daily_loss_pct: float = 0.0,
    weekly_loss_pct: float = 0.0,
    consecutive_losses: int = 0,
    max_daily_loss_pct: float | None = None,
    max_cluster_risk_pct: float | None = None,
) -> dict[str, Any]:
    budget = load_risk_budget()
    if max_daily_loss_pct is None:
        max_daily_loss_pct = float(budget["max_daily_loss_pct"])
    if max_cluster_risk_pct is None:
        max_cluster_risk_pct = float(budget["max_cluster_risk_pct"])
    checks: list[dict[str, str]] = []

    errors = validate_ticket(ticket)
    checks.append(
        _check(
            "ticket discipline",
            "block" if errors else "pass",
            "; ".join(errors) if errors else "trigger/invalidation/target/RR/risk/expiry valid",
        )
    )
    if "AUTO-DRAFT" in ticket.thesis or "mechanical placeholder" in " ".join(ticket.unknowns):
        checks.append(
            _check(
                "human levels",
                "block",
                "auto-draft mechanical levels must be replaced/confirmed by human structure levels",
            )
        )
    else:
        checks.append(_check("human levels", "pass", "no auto-draft placeholder marker"))

    rr = reward_risk(ticket)
    if rr is None:
        checks.append(_check("reward/risk", "block", "not calculable"))
    elif rr < float(budget["min_reward_risk"]):
        checks.append(_check("reward/risk", "block", f"{rr:.2f}R below {float(budget['min_reward_risk']):.2f}R"))
    elif rr < float(budget["preferred_reward_risk"]):
        checks.append(_check("reward/risk", "warn", f"{rr:.2f}R acceptable but thin"))
    else:
        checks.append(_check("reward/risk", "pass", f"{rr:.2f}R"))

    if current_price and ticket.trigger and ticket.invalidation:
        risk_distance = abs(ticket.trigger - ticket.invalidation)
        chase = abs(current_price - ticket.trigger) / risk_distance if risk_distance else 0
        invalidated = (
            ticket.side == "long" and current_price <= ticket.invalidation
        ) or (ticket.side == "short" and current_price >= ticket.invalidation)
        past_target = ticket.target and (
            (ticket.side == "long" and current_price >= ticket.target)
            or (ticket.side == "short" and current_price <= ticket.target)
        )
        if invalidated:
            checks.append(_check("price location", "block", f"current {current_price:g} beyond invalidation"))
        elif past_target:
            checks.append(_check("price location", "block", f"current {current_price:g} already at/past target"))
        elif chase > 0.5:
            checks.append(
                _check(
                    "price location",
                    "warn",
                    f"current {current_price:g} is {chase:.2f}R from trigger; chase risk",
                )
            )
        else:
            checks.append(_check("price location", "pass", f"current {current_price:g} near trigger"))
    else:
        checks.append(_check("price location", "warn", "current price unavailable"))

    if regime:
        multiplier = float(regime.get("size_multiplier", 1.0))
        if multiplier == 0:
            checks.append(_check("regime", "block", f"{regime['label']} size x0; no new event risk"))
        elif multiplier < 1:
            checks.append(
                _check(
                    "regime",
                    "warn",
                    f"{regime['label']} fit {regime['fit']:.2f}; size x{multiplier}",
                )
            )
        else:
            checks.append(_check("regime", "pass", f"{regime['label']} fit {regime['fit']:.2f}"))
    else:
        checks.append(_check("regime", "warn", "regime unavailable"))

    if aoying:
        if aoying["bucket"] == "ignore":
            checks.append(_check("aoying score", "block", f"{aoying['total']:.1f} ignore"))
        elif aoying["bucket"] == "fade_or_trap_watch":
            checks.append(_check("aoying score", "warn", f"{aoying['total']:.1f} fade/trap watch"))
        else:
            checks.append(
                _check("aoying score", "pass", f"{aoying['total']:.1f} {aoying['bucket']}")
            )
    else:
        checks.append(_check("aoying score", "warn", "event score unavailable"))

    if crowded:
        trap = float(crowded.get("trap_score") or 0)
        side = crowded.get("side")
        against = (ticket.side == "long" and side == "long") or (
            ticket.side == "short" and side == "short"
        )
        if trap >= 70 and against:
            checks.append(
                _check("crowded trap", "block", f"{crowded['label']} trap {trap:.1f} against ticket side")
            )
        elif trap >= 50:
            checks.append(_check("crowded trap", "warn", f"{crowded['label']} trap {trap:.1f}"))
        else:
            checks.append(_check("crowded trap", "pass", f"{crowded['label']} trap {trap:.1f}"))
    else:
        checks.append(_check("crowded trap", "warn", "crowded data unavailable"))


    if derivatives:
        cascade = float(derivatives.get("cascade_score") or 0)
        labels = derivatives.get("labels") or []
        imbalance = float(derivatives.get("liquidation_imbalance") or 0)
        basis = float(derivatives.get("basis_bps") or 0)
        against = (ticket.side == "long" and imbalance >= 0.5) or (
            ticket.side == "short" and imbalance <= -0.5
        )
        if cascade >= 75 and against:
            checks.append(
                _check(
                    "derivatives cascade",
                    "block",
                    f"cascade {cascade:.1f} {','.join(labels)} forced flow against ticket side",
                )
            )
        elif cascade >= 45 or abs(basis) >= 30:
            checks.append(
                _check(
                    "derivatives cascade",
                    "warn",
                    f"cascade {cascade:.1f} {','.join(labels)} basis {basis:.1f}bp",
                )
            )
        else:
            checks.append(
                _check(
                    "derivatives cascade",
                    "pass",
                    f"cascade {cascade:.1f} basis {basis:.1f}bp",
                )
            )
    elif ticket.symbol in {"BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE"}:
        checks.append(_check("derivatives cascade", "warn", "derivatives snapshot unavailable"))

    cluster_risk = sum(
        other.max_risk_pct
        for other in open_tickets or []
        if other.id != ticket.id
        and other.status in {"approved", "open", "watch"}
        and (other.cluster == ticket.cluster or other.symbol == ticket.symbol)
    )
    total_cluster = cluster_risk + ticket.max_risk_pct
    if total_cluster > max_cluster_risk_pct:
        checks.append(
            _check(
                "cluster risk",
                "block",
                f"cluster risk {total_cluster:.2f}% > {max_cluster_risk_pct:.2f}%",
            )
        )
    elif cluster_risk > 0:
        checks.append(_check("cluster risk", "warn", f"existing cluster risk {cluster_risk:.2f}%"))
    else:
        checks.append(_check("cluster risk", "pass", "no correlated open ticket risk"))

    if daily_loss_pct >= max_daily_loss_pct:
        checks.append(
            _check("daily loss", "block", f"daily loss {daily_loss_pct:.2f}% >= {max_daily_loss_pct:.2f}%")
        )
    elif daily_loss_pct >= max_daily_loss_pct * 0.5:
        checks.append(_check("daily loss", "warn", f"daily loss {daily_loss_pct:.2f}%"))
    else:
        checks.append(_check("daily loss", "pass", f"daily loss {daily_loss_pct:.2f}%"))

    open_risk = sum(
        other.max_risk_pct
        for other in open_tickets or []
        if other.id != ticket.id and other.status in {"approved", "open", "watch"}
    )
    total_open = open_risk + ticket.max_risk_pct
    max_open = float(budget["max_open_risk_pct"])
    if total_open > max_open:
        checks.append(_check("open risk", "block", f"total open risk {total_open:.2f}% > {max_open:.2f}%"))
    elif open_risk > 0:
        checks.append(_check("open risk", "warn", f"existing open risk {open_risk:.2f}%"))
    else:
        checks.append(_check("open risk", "pass", "no other open ticket risk"))

    max_weekly = float(budget["max_weekly_loss_pct"])
    if weekly_loss_pct >= max_weekly:
        checks.append(_check("weekly loss", "block", f"weekly loss {weekly_loss_pct:.2f}% >= {max_weekly:.2f}%"))
    elif weekly_loss_pct >= max_weekly * 0.5:
        checks.append(_check("weekly loss", "warn", f"weekly loss {weekly_loss_pct:.2f}%"))
    else:
        checks.append(_check("weekly loss", "pass", f"weekly loss {weekly_loss_pct:.2f}%"))

    max_streak = int(budget["max_consecutive_losses"])
    if consecutive_losses >= max_streak:
        checks.append(_check("loss streak", "block", f"{consecutive_losses} consecutive losses; pause and review"))
    elif consecutive_losses >= max_streak - 1:
        checks.append(_check("loss streak", "warn", f"{consecutive_losses} consecutive losses"))
    else:
        checks.append(_check("loss streak", "pass", f"{consecutive_losses} consecutive losses"))

    if calendar_soon:
        checks.append(
            _check("calendar", "warn", "nearby catalyst: " + "; ".join(calendar_soon[:3]))
        )
    else:
        checks.append(_check("calendar", "pass", "no stored catalyst in next 24h window"))

    sizing = {}
    if equity and ticket.trigger and ticket.invalidation:
        multiplier = float((regime or {}).get("size_multiplier", 1.0))
        effective_risk = ticket.max_risk_pct * multiplier
        sizing = size_position(equity, effective_risk, ticket.trigger, ticket.invalidation)
        sizing["effective_risk_pct"] = round(effective_risk, 4)

    blocks = [check for check in checks if check["status"] == "block"]
    warns = [check for check in checks if check["status"] == "warn"]
    verdict = "BLOCK" if blocks else "WARN" if warns else "PASS"
    return {
        "ticket_id": ticket.id,
        "symbol": ticket.symbol,
        "side": ticket.side,
        "verdict": verdict,
        "checks": checks,
        "blocks": blocks,
        "warns": warns,
        "sizing": sizing,
        "checked_at": utcnow().isoformat(),
        "note": "Preflight is a discipline gate, not an order. Human approval remains separate.",
    }


def render_preflight(result: dict[str, Any]) -> str:
    lines = [
        f"# Preflight {result['verdict']} · {result['symbol']} {result['side'].upper()} "
        f"`{result['ticket_id'][:10]}`",
        "",
    ]
    for check in result["checks"]:
        lines.append(f"- [{check['status'].upper()}] {check['name']}: {check['detail']}")
    if result["sizing"]:
        lines.extend(["", "Sizing:"])
        lines.extend(f"- {key}={value}" for key, value in result["sizing"].items())
    lines.extend(["", result["note"]])
    return "\n".join(lines) + "\n"
