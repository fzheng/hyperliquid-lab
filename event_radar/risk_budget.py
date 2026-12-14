from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "version": 1,
    "base_ticket_risk_pct": 0.25,
    "max_ticket_risk_pct": 0.5,
    "max_cluster_risk_pct": 0.5,
    "max_open_risk_pct": 1.0,
    "max_daily_loss_pct": 1.0,
    "max_weekly_loss_pct": 2.0,
    "max_satellite_drawdown_pct": 5.0,
    "max_notional_pct": 20.0,
    "min_reward_risk": 1.5,
    "preferred_reward_risk": 2.0,
    "max_consecutive_losses": 4,
}

def _candidate_paths() -> list[Path]:
    paths=[]
    env=os.environ.get("AOYING_RISK_BUDGET")
    if env: paths.append(Path(env))
    paths.append(Path("data/risk_budget.json"))
    paths.append(Path(__file__).resolve().parent.parent / "risk_budget.json")
    return paths

def load_risk_budget() -> dict[str, Any]:
    budget=dict(DEFAULTS)
    for path in _candidate_paths():
        if path.exists():
            data=json.loads(path.read_text())
            budget.update({k:v for k,v in data.items() if k in DEFAULTS or k=="notes"})
            budget["_source"]=str(path)
            break
    errors=validate_risk_budget(budget)
    if errors:
        raise ValueError("invalid risk budget: "+"; ".join(errors))
    return budget

def validate_risk_budget(b: dict[str, Any]) -> list[str]:
    errors=[]
    positive=["base_ticket_risk_pct","max_ticket_risk_pct","max_cluster_risk_pct","max_open_risk_pct","max_daily_loss_pct","max_weekly_loss_pct","max_satellite_drawdown_pct","max_notional_pct","min_reward_risk","preferred_reward_risk"]
    for key in positive:
        if float(b.get(key,0))<=0: errors.append(f"{key} must be >0")
    if b["base_ticket_risk_pct"]>b["max_ticket_risk_pct"]: errors.append("base ticket risk exceeds max ticket risk")
    if b["max_ticket_risk_pct"]>b["max_cluster_risk_pct"]: errors.append("max ticket risk exceeds cluster risk")
    if b["max_cluster_risk_pct"]>b["max_open_risk_pct"]: errors.append("cluster risk exceeds open risk")
    if b["max_daily_loss_pct"]>b["max_weekly_loss_pct"]: errors.append("daily loss exceeds weekly loss")
    if b["max_weekly_loss_pct"]>b["max_satellite_drawdown_pct"]: errors.append("weekly loss exceeds satellite drawdown")
    if b["preferred_reward_risk"]<b["min_reward_risk"]: errors.append("preferred RR below minimum RR")
    if int(b.get("max_consecutive_losses",0))<1: errors.append("max_consecutive_losses must be >=1")
    return errors

def render_risk_budget(budget: dict[str, Any], equity: float|None=None) -> str:
    lines=["# Aoying risk budget v1", "", f"Source: {budget.get('_source','built-in defaults')}", ""]
    labels=[
        ("base_ticket_risk_pct","Base ticket risk"),("max_ticket_risk_pct","Max single ticket risk"),
        ("max_cluster_risk_pct","Max cluster risk"),("max_open_risk_pct","Max total open risk"),
        ("max_daily_loss_pct","Daily loss stop"),("max_weekly_loss_pct","Weekly loss stop"),
        ("max_satellite_drawdown_pct","Satellite drawdown stop/review"),("max_notional_pct","Max notional per ticket"),
    ]
    for key,label in labels:
        pct=float(budget[key]); dollars=f" (${equity*pct/100:,.2f})" if equity else ""
        lines.append(f"- {label}: {pct:.2f}% of equity{dollars}")
    lines += [f"- Minimum reward/risk: {budget['min_reward_risk']:.2f}R",
              f"- Preferred reward/risk: {budget['preferred_reward_risk']:.2f}R",
              f"- Pause after consecutive losses: {budget['max_consecutive_losses']}",
              "", "Regime size multiplier scales base ticket risk. Hitting a stop means no new event risk and review; never average down to recover."]
    return "\n".join(lines)+"\n"
