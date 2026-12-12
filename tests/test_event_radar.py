import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from event_radar.entities import match_entities, transmission_paths
from event_radar.ingest import Source, normalize_event, parse_feed
from event_radar.models import Event, iso, utcnow
from event_radar.scoring import score_event
from event_radar.store import EventStore
from event_radar.tickets import create_ticket, size_position, validate_ticket


class EventRadarTests(unittest.TestCase):
    def test_entity_matching_and_transmission(self):
        entities = match_entities("NVIDIA guidance lifts Micron and $AVGO")
        self.assertIn("NVDA", entities)
        self.assertIn("MU", entities)
        self.assertIn("AVGO", entities)
        paths = transmission_paths(["TSLA"])
        self.assertTrue(any(p["symbol"] == "DOGE" for p in paths))

    def test_priced_in_and_staleness_reduce_score(self):
        fresh = Event(
            source="test",
            title="NVIDIA unexpected approval",
            published_at=iso(utcnow()),
            entities=["NVDA"],
            credibility=0.95,
            surprise=0.9,
            priced_in=0.1,
            positioning=-0.6,
            direction=1,
        )
        stale_priced = Event(
            source="test",
            title="NVIDIA unexpected approval",
            published_at=iso(utcnow() - timedelta(days=5)),
            entities=["NVDA"],
            credibility=0.95,
            surprise=0.9,
            priced_in=0.95,
            positioning=-0.6,
            direction=1,
            url="different",
        )
        self.assertGreater(score_event(fresh).total, score_event(stale_priced).total)

    def test_store_keeps_first_observed_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "radar.db")
            event = normalize_event(
                Event(
                    source="test",
                    title="Bitcoin liquidation cascade",
                    published_at=iso(utcnow()),
                    url="https://example.invalid/btc",
                )
            )
            inserted, _ = store.upsert_event(event)
            duplicate = Event.from_dict({**event.to_dict(), "body": "rewritten later"})
            inserted_again, _ = store.upsert_event(duplicate)
            found = store.get_event(event.id)
            store.close()
            self.assertTrue(inserted)
            self.assertFalse(inserted_again)
            self.assertEqual(found[0].body, "")

    def test_rss_parse(self):
        xml = """<?xml version="1.0"?>
        <rss><channel><item>
          <title>Micron raises guidance</title>
          <description>Memory demand improves</description>
          <link>https://example.invalid/mu</link>
          <pubDate>Fri, 11 Dec 2026 12:00:00 GMT</pubDate>
        </item></channel></rss>"""
        events = parse_feed(xml, Source(name="test", url="https://example.invalid", credibility=0.8))
        self.assertEqual(len(events), 1)
        self.assertIn("MU", events[0].entities)
        self.assertEqual(events[0].direction, 1)

    def test_ticket_validation_and_sizing(self):
        event = normalize_event(
            Event(
                source="test",
                title="NVIDIA raises guidance",
                published_at=iso(utcnow()),
                entities=["NVDA"],
                credibility=0.9,
                surprise=0.8,
                priced_in=0.3,
                direction=1,
            )
        )
        score = score_event(event)
        ticket = create_ticket(
            event,
            score,
            symbol="MU",
            side="long",
            trigger=100,
            invalidation=97.5,
            target=106,
            equity=100000,
            risk_pct=0.25,
        )
        self.assertEqual(validate_ticket(ticket), [])
        self.assertEqual(ticket.sizing["risk_budget"], 250.0)
        self.assertEqual(ticket.sizing["quantity"], 100.0)

        bad = create_ticket(event, score, symbol="MU", side="long", trigger=100, invalidation=99, target=101)
        self.assertTrue(validate_ticket(bad))

    def test_routine_fed_release_is_not_a_rates_event(self):
        event = normalize_event(
            Event(
                source="Federal Reserve",
                title="Federal Reserve Board announces approval of application by First Bancorp",
                published_at=iso(utcnow()),
                credibility=0.97,
            )
        )
        self.assertNotIn("FED", event.entities)
        self.assertIn("routine", event.tags)
        self.assertLess(score_event(event).total, 45)

    def test_position_size_caps_notional(self):
        sizing = size_position(100000, 1.0, 100, 99.9, max_notional_pct=20)
        self.assertEqual(sizing["notional"], 20000.0)
        self.assertEqual(sizing["capped_by_notional"], 1.0)


if __name__ == "__main__":
    unittest.main()
