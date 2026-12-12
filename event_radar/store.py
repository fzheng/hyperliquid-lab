from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import Event, Score, Ticket, iso, utcnow
from .scoring import score_event


class EventStore:
    """SQLite point-in-time store.

    The first observed copy of an event wins.  Later duplicates do not rewrite
    published_at/observed_at, which keeps backtests honest about what was
    knowable at the time.
    """

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Webhook handler threads share this store; SQLite serializes writes.
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                published_at TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT,
                score REAL NOT NULL,
                grade TEXT NOT NULL,
                payload TEXT NOT NULL,
                score_payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_published ON events(published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_events_score ON events(score DESC);

            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status, created_at DESC);

            CREATE TABLE IF NOT EXISTS calendar_events (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                event_date TEXT NOT NULL,
                timing TEXT NOT NULL,
                source TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_calendar_date ON calendar_events(event_date, symbol);

            CREATE TABLE IF NOT EXISTS reactions (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_reactions_event ON reactions(event_id, observed_at);

            CREATE TABLE IF NOT EXISTS outcomes (
                id TEXT PRIMARY KEY,
                ticket_id TEXT NOT NULL,
                status TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_outcomes_ticket ON outcomes(ticket_id, recorded_at);

            CREATE TABLE IF NOT EXISTS alerts (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                cluster_key TEXT NOT NULL,
                channel TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                score REAL NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_alerts_cluster ON alerts(cluster_key, sent_at DESC);
            CREATE INDEX IF NOT EXISTS idx_alerts_event ON alerts(event_id, sent_at DESC);

            CREATE TABLE IF NOT EXISTS positioning_snapshots (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                kind TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_positioning_symbol
                ON positioning_snapshots(symbol, kind, observed_at DESC);

            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY,
                family TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_experiments_family
                ON experiments(family, created_at DESC);

            CREATE TABLE IF NOT EXISTS experiment_runs (
                id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL,
                run_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_experiment_runs_exp
                ON experiment_runs(experiment_id, run_at DESC);

            CREATE TABLE IF NOT EXISTS journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id TEXT,
                action TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                payload TEXT DEFAULT '{}'
            );
            """
        )
        self.conn.commit()

    def upsert_event(self, event: Event) -> tuple[bool, Score]:
        score = score_event(event)
        cursor = self.conn.execute(
            """
            INSERT OR IGNORE INTO events
            (id, published_at, observed_at, source, title, url, score, grade, payload, score_payload)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.id,
                event.published_at,
                event.observed_at,
                event.source,
                event.title,
                event.url,
                score.total,
                score.grade,
                json.dumps(event.to_dict(), ensure_ascii=False),
                json.dumps(score.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()
        return cursor.rowcount > 0, score

    def get_event(self, event_id_or_prefix: str) -> tuple[Event, Score] | None:
        row = self.conn.execute(
            "SELECT * FROM events WHERE id = ? OR id LIKE ? ORDER BY published_at DESC LIMIT 1",
            (event_id_or_prefix, f"{event_id_or_prefix}%"),
        ).fetchone()
        if row is None:
            return None
        return (
            Event.from_dict(json.loads(row["payload"])),
            Score(**json.loads(row["score_payload"])),
        )

    def list_events(self, min_score: float = 0.0, limit: int = 30) -> list[tuple[Event, Score]]:
        rows = self.conn.execute(
            """
            SELECT * FROM events
            WHERE score >= ?
            ORDER BY score DESC, published_at DESC
            LIMIT ?
            """,
            (min_score, limit),
        ).fetchall()
        return [
            (Event.from_dict(json.loads(r["payload"])), Score(**json.loads(r["score_payload"])))
            for r in rows
        ]

    def list_events_observed_between(
        self, start_iso: str, end_iso: str, limit: int = 500
    ) -> list[tuple[Event, Score]]:
        rows = self.conn.execute(
            """
            SELECT * FROM events
            WHERE observed_at >= ? AND observed_at < ?
            ORDER BY score DESC, observed_at DESC
            LIMIT ?
            """,
            (start_iso, end_iso, limit),
        ).fetchall()
        return [
            (Event.from_dict(json.loads(r["payload"])), Score(**json.loads(r["score_payload"])))
            for r in rows
        ]

    def record_alert(self, alert: dict) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO alerts
            (id, event_id, cluster_key, channel, sent_at, score, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert["id"],
                alert["event_id"],
                alert["cluster_key"],
                alert["channel"],
                alert["sent_at"],
                alert["score"],
                json.dumps(alert, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def last_alert_for_cluster(self, cluster_key: str) -> dict | None:
        row = self.conn.execute(
            "SELECT payload FROM alerts WHERE cluster_key = ? ORDER BY sent_at DESC LIMIT 1",
            (cluster_key,),
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def alert_for_event(self, event_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT payload FROM alerts WHERE event_id = ? ORDER BY sent_at DESC LIMIT 1",
            (event_id,),
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_alerts_between(self, start_iso: str, end_iso: str, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT payload FROM alerts
            WHERE sent_at >= ? AND sent_at < ?
            ORDER BY sent_at DESC LIMIT ?
            """,
            (start_iso, end_iso, limit),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_positioning_snapshot(self, snapshot: dict) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO positioning_snapshots
            (id, symbol, kind, observed_at, payload) VALUES (?, ?, ?, ?, ?)
            """,
            (
                snapshot["id"],
                snapshot["symbol"],
                snapshot["kind"],
                snapshot["observed_at"],
                json.dumps(snapshot, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def latest_positioning_snapshot(self, symbol: str, kind: str) -> dict | None:
        row = self.conn.execute(
            """
            SELECT payload FROM positioning_snapshots
            WHERE symbol = ? AND kind = ? ORDER BY observed_at DESC LIMIT 1
            """,
            (symbol.upper(), kind),
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_positioning_snapshots(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT payload FROM positioning_snapshots ORDER BY observed_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_experiment(self, experiment: dict) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO experiments
            (id, family, name, status, created_at, payload) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                experiment["id"],
                experiment["family"],
                experiment["name"],
                experiment["status"],
                experiment["created_at"],
                json.dumps(experiment, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def get_experiment(self, prefix: str) -> dict | None:
        rows = self.conn.execute(
            "SELECT payload FROM experiments WHERE id LIKE ? ORDER BY created_at DESC",
            (prefix + "%",),
        ).fetchall()
        if not rows:
            return None
        if len(rows) > 1 and len(prefix) < 12:
            raise ValueError(f"experiment prefix {prefix!r} is ambiguous")
        return json.loads(rows[0]["payload"])

    def list_experiments(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT payload FROM experiments ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def family_trial_count(self, family: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM experiments WHERE family = ?", (family,)
        ).fetchone()
        return int(row["n"])

    def save_experiment_run(self, run: dict) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO experiment_runs
            (id, experiment_id, run_at, payload) VALUES (?, ?, ?, ?)
            """,
            (
                run["id"],
                run["experiment_id"],
                run["run_at"],
                json.dumps(run, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def list_experiment_runs(self, experiment_id: str) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT payload FROM experiment_runs
            WHERE experiment_id = ? ORDER BY run_at DESC
            """,
            (experiment_id,),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def recent_events(self, limit: int = 300) -> list[Event]:
        rows = self.conn.execute(
            "SELECT * FROM events ORDER BY published_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [Event.from_dict(json.loads(row["payload"])) for row in rows]

    def upsert_calendar_event(self, calendar_event) -> bool:
        """Insert or refresh a future calendar item.

        Unlike occurred events, calendar entries are forecasts and may move;
        refreshing them is correct, while observed_at in the payload records
        the latest check.
        """
        existing = self.conn.execute(
            "SELECT id FROM calendar_events WHERE id = ?", (calendar_event.id,)
        ).fetchone()
        self.conn.execute(
            """
            INSERT OR REPLACE INTO calendar_events
            (id, symbol, event_date, timing, source, observed_at, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                calendar_event.id,
                calendar_event.symbol,
                calendar_event.event_date,
                calendar_event.timing,
                calendar_event.source,
                calendar_event.observed_at,
                json.dumps(calendar_event.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()
        return existing is None

    def list_calendar_events(
        self, start_date: str | None = None, end_date: str | None = None, limit: int = 100
    ):
        from .earnings import CalendarEvent

        clauses = []
        params: list = []
        if start_date:
            clauses.append("event_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("event_date <= ?")
            params.append(end_date)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM calendar_events {where} ORDER BY event_date, timing, symbol LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [CalendarEvent.from_dict(json.loads(row["payload"])) for row in rows]

    def save_reaction(self, reaction) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO reactions (id, event_id, symbol, observed_at, payload)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                reaction.id,
                reaction.event_id,
                reaction.symbol,
                reaction.observed_at,
                json.dumps(reaction.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def list_reactions(self, event_id: str | None = None, limit: int = 30):
        from .reactions import Reaction

        if event_id:
            rows = self.conn.execute(
                """
                SELECT * FROM reactions WHERE event_id LIKE ?
                ORDER BY observed_at DESC LIMIT ?
                """,
                (f"{event_id}%", limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM reactions ORDER BY observed_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Reaction.from_dict(json.loads(row["payload"])) for row in rows]

    def save_ticket(self, ticket: Ticket) -> Ticket:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO tickets (id, event_id, symbol, status, created_at, payload)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                ticket.id,
                ticket.event_id,
                ticket.symbol,
                ticket.status,
                ticket.created_at,
                json.dumps(ticket.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()
        return ticket

    def get_ticket(self, ticket_id_or_prefix: str) -> Ticket | None:
        row = self.conn.execute(
            "SELECT * FROM tickets WHERE id = ? OR id LIKE ? ORDER BY created_at DESC LIMIT 1",
            (ticket_id_or_prefix, f"{ticket_id_or_prefix}%"),
        ).fetchone()
        return Ticket.from_dict(json.loads(row["payload"])) if row else None

    def list_tickets(self, status: str | None = None, limit: int = 30) -> list[Ticket]:
        if status:
            rows = self.conn.execute(
                "SELECT * FROM tickets WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM tickets ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Ticket.from_dict(json.loads(r["payload"])) for r in rows]

    def set_ticket_status(self, ticket: Ticket, status: str, note: str = "") -> Ticket:
        ticket.status = status
        self.save_ticket(ticket)
        self.add_journal(ticket.id, f"status:{status}", note, ticket.to_dict())
        return ticket

    def save_outcome(self, outcome) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO outcomes (id, ticket_id, status, recorded_at, payload)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                outcome.id,
                outcome.ticket_id,
                outcome.status,
                outcome.recorded_at,
                json.dumps(outcome.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()
        self.add_journal(outcome.ticket_id, f"outcome:{outcome.status}", outcome.reason, outcome.to_dict())

    def list_outcomes(self, ticket_id: str | None = None, limit: int = 200):
        from .outcomes import TicketOutcome

        if ticket_id:
            rows = self.conn.execute(
                """
                SELECT * FROM outcomes WHERE ticket_id LIKE ?
                ORDER BY recorded_at DESC LIMIT ?
                """,
                (f"{ticket_id}%", limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM outcomes ORDER BY recorded_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [TicketOutcome.from_dict(json.loads(row["payload"])) for row in rows]

    def add_journal(
        self, ticket_id: str | None, action: str, note: str = "", payload: dict | None = None
    ) -> None:
        self.conn.execute(
            "INSERT INTO journal (ticket_id, action, note, created_at, payload) VALUES (?, ?, ?, ?, ?)",
            (
                ticket_id,
                action,
                note,
                iso(utcnow()),
                json.dumps(payload or {}, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def list_journal(self, limit: int = 30) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM journal ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]
