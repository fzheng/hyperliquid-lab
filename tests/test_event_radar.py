import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from event_radar.earnings import parse_nasdaq_earnings
from event_radar.entities import match_entities, transmission_paths
from event_radar.ingest import Source, normalize_event, parse_feed
from event_radar.alerts import alert_cluster_key, alert_decision, build_alert, dispatch_alert
from event_radar.aoying import aoying_score, rank_aoying_events
from event_radar.attention import (
    build_attention,
    event_attention,
    market_heat,
    parse_equity_bars,
    parse_hyperliquid_contexts,
    render_attention,
)
from event_radar.aoying_daily import build_aoying_daily, render_aoying_daily
from event_radar.crowded import analyze_crypto, analyze_equity
from event_radar.derivatives import analyze_derivatives, parse_okx_liquidations
from event_radar.daily import render_daily_report
from event_radar.draft import draft_ticket, propose_levels
from event_radar.exchanges import parse_binance_articles, parse_okx_announcements
from event_radar.macro import parse_fomc_calendar, parse_nasdaq_economic
from event_radar.models import Event, Ticket, iso, utcnow
from event_radar.newsflow import event_from_payload, is_near_duplicate
from event_radar.outcomes import build_outcome, review_outcomes
from event_radar.positioning import (
    parse_finra_short_volume,
    parse_nasdaq_option_chain,
    parse_nasdaq_short_interest,
)
from event_radar.preflight import preflight_ticket
from event_radar.risk_budget import load_risk_budget, validate_risk_budget
from event_radar.samples import build_samples, export_csv, export_jsonl, summarize_samples
from event_radar.outcomes import build_outcome
from event_radar.prices import parse_alpaca_bars, parse_polygon_bars, parse_yahoo_chart
from event_radar.regime import classify_regime
from event_radar.reactions import PriceBar, compute_reaction, estimate_priced_in
from event_radar.scoring import score_event
from event_radar.sec import SecConfigurationError, filing_events_from_submissions, sec_user_agent
from event_radar.store import EventStore
from event_radar.transmission import discover_second_order, transmission_graph
from event_radar.validation import make_run, metrics_from_r, register_experiment, walk_forward_folds
from event_radar.tickets import create_ticket, size_position, validate_ticket
from event_radar.xsource import DEFAULT_WATCH_ACCOUNTS, build_authorize_url, events_from_x_payload, load_accounts, newest_id, pkce_pair
from event_radar.newsflow import load_author_credibility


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

    def test_sec_8k_items_become_scored_events(self):
        submissions = {
            "filings": {
                "recent": {
                    "accessionNumber": ["0001045810-26-000001"],
                    "filingDate": ["2026-12-11"],
                    "reportDate": ["2026-12-11"],
                    "acceptanceDateTime": ["2026-12-11T21:05:00.000Z"],
                    "form": ["8-K"],
                    "items": ["2.02,9.01"],
                    "primaryDocument": ["nvda-20261211.htm"],
                    "primaryDocDescription": ["8-K"],
                    "isXBRL": [1],
                    "isInlineXBRL": [1],
                }
            }
        }
        events = filing_events_from_submissions(
            "NVDA", "NVIDIA CORP", 1045810, submissions, forms={"8-K"}
        )
        self.assertEqual(len(events), 1)
        self.assertIn("earnings/results of operations", events[0].title)
        self.assertIn("earnings", events[0].tags)
        self.assertEqual(events[0].metadata["accession_number"], "0001045810-26-000001")
        self.assertIn("/Archives/edgar/data/1045810/000104581026000001/", events[0].url)

    def test_sec_user_agent_requires_real_contact(self):
        with self.assertRaises(SecConfigurationError):
            sec_user_agent("event-radar local research")
        self.assertEqual(
            sec_user_agent("Feng Research feng@example.org"),
            "Feng Research feng@example.org",
        )

    def test_nasdaq_earnings_parse_and_calendar_store(self):
        payload = {
            "data": {
                "asOf": "Thu, Dec 17, 2026",
                "rows": [
                    {
                        "symbol": "MU",
                        "name": "Micron Technology, Inc.",
                        "time": "time-after-hours",
                        "marketCap": "$1",
                        "fiscalQuarterEnding": "Nov/2026",
                        "epsForecast": "$1.00",
                        "noOfEsts": "8",
                        "lastYearRptDt": "12/17/2025",
                        "lastYearEPS": "$0.50",
                    }
                ],
            }
        }
        events = parse_nasdaq_earnings(payload, date(2026, 12, 17))
        self.assertEqual(events[0].symbol, "MU")
        self.assertEqual(events[0].timing, "after_hours")
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "radar.db")
            self.assertTrue(store.upsert_calendar_event(events[0]))
            self.assertFalse(store.upsert_calendar_event(events[0]))
            listed = store.list_calendar_events("2026-12-01", "2026-12-31")
            store.close()
            self.assertEqual([event.symbol for event in listed], ["MU"])

    def test_price_reaction_and_priced_in_estimate(self):
        event_time = utcnow() - timedelta(hours=2)
        event = Event(
            source="test",
            source_type="manual",
            title="BTC event",
            published_at=iso(event_time),
            entities=["BTC"],
            direction=1,
        )
        bars = []
        for minute in range(-60, 121):
            price = 100.0
            volume = 10.0
            if minute >= 60:
                price = 103.0
                volume = 30.0
            elif minute >= 15:
                price = 101.5
                volume = 20.0
            elif minute >= 1:
                price = 100.5
            bars.append(
                PriceBar(
                    timestamp=iso(event_time + timedelta(minutes=minute)),
                    open=price,
                    high=price * 1.01,
                    low=price * 0.99,
                    close=price,
                    volume=volume,
                )
            )
        reaction = compute_reaction(event, "BTC", bars, "fixture")
        self.assertEqual(reaction.horizons["60"]["return_pct"], 3.0)
        self.assertGreater(reaction.volume_ratio_60m, 1.0)
        self.assertGreater(reaction.priced_in_estimate, 0.7)
        self.assertLess(estimate_priced_in(-3.0, 1, 3.0), estimate_priced_in(3.0, 1, 3.0))

    def test_ticket_outcome_r_and_review(self):
        ticket = Ticket(
            event_id="event1",
            symbol="MU",
            side="long",
            thesis="test",
            forced_flow="test",
            trigger=100.0,
            invalidation=97.5,
            target=106.0,
            sizing={"quantity": 100.0, "effective_risk": 250.0},
        )
        win = build_outcome(
            ticket,
            status="closed",
            entry_price=100.5,
            exit_price=106.0,
            fees=5.0,
            mfe_r=2.4,
            mae_r=-0.4,
            exit_reason="target",
            mistake_tags=["late"],
        )
        self.assertAlmostEqual(win.realized_pnl, 545.0)
        self.assertAlmostEqual(win.realized_r, 2.18)
        self.assertGreater(win.slippage_bps, 0)
        skipped = build_outcome(
            ticket,
            status="skipped",
            reason="gap above pass level",
        )
        # Same ticket: review uses latest revision only.
        review = review_outcomes([win, skipped])
        self.assertEqual(review["tickets_with_outcomes"], 1)
        self.assertEqual(review["status_counts"], {"skipped": 1})
        self.assertEqual(review["skip_reasons"], ["gap above pass level"])

    def test_x_payload_normalization_and_near_duplicate(self):
        event = event_from_payload(
            {
                "id": "123",
                "author_username": "elonmusk",
                "text": "Tesla raises guidance after record revenue",
                "created_at": iso(utcnow()),
            }
        )
        self.assertEqual(event.url, "https://x.com/elonmusk/status/123")
        self.assertIn("TSLA", event.entities)
        self.assertEqual(event.direction, 1)
        self.assertGreater(event.credibility, 0.7)
        duplicate = event_from_payload(
            {
                "id": "124",
                "author_username": "cnbc",
                "text": "Tesla raises guidance after record revenue today",
                "created_at": iso(utcnow()),
            }
        )
        self.assertIsNotNone(is_near_duplicate(duplicate, [event]))

    def test_macro_and_exchange_parsers(self):
        macro = parse_nasdaq_economic(
            {
                "data": {
                    "rows": [
                        {
                            "gmt": "08:30",
                            "country": "United States",
                            "eventName": "Core CPI",
                            "consensus": "0.3%",
                            "previous": "0.2%",
                        },
                        {
                            "gmt": "08:30",
                            "country": "United States",
                            "eventName": "Redbook",
                            "consensus": "",
                            "previous": "9.6%",
                        },
                    ]
                }
            },
            date(2026, 12, 16),
        )
        self.assertEqual(len(macro), 1)
        self.assertEqual(macro[0].symbol, "CPI")
        self.assertEqual(macro[0].metadata["importance"], 5)

        fomc = parse_fomc_calendar(
            "<p>2027 FOMC Meetings January 26-27 March 16-17* Back to Top</p>",
            years=[2027],
        )
        self.assertEqual([item.event_date for item in fomc], ["2027-01-27", "2027-03-17"])
        self.assertTrue(fomc[1].metadata["summary_of_economic_projections"])

        binance = parse_binance_articles(
            {
                "data": {
                    "articles": [
                        {
                            "id": 1,
                            "code": "abc",
                            "title": "Binance Will List Example (EXMPL)",
                        }
                    ]
                }
            },
            48,
        )
        self.assertEqual(binance[0].entities, ["EXMPL"])
        self.assertEqual(binance[0].direction, 1)

        okx = parse_okx_announcements(
            {
                "data": [
                    {
                        "details": [
                            {
                                "title": "OKX to delist ACE spot trading pairs",
                                "url": "https://www.okx.com/help/example",
                                "pTime": "1792751410619",
                            }
                        ]
                    }
                ]
            },
            "announcements-delistings",
        )
        self.assertEqual(okx[0].direction, -1)
        self.assertIn("delisting", okx[0].tags)

    def test_equity_price_parsers(self):
        yahoo = parse_yahoo_chart(
            {
                "chart": {
                    "result": [
                        {
                            "timestamp": [1797000000, 1797000060],
                            "indicators": {
                                "quote": [
                                    {
                                        "open": [100, 101],
                                        "high": [102, 103],
                                        "low": [99, 100],
                                        "close": [101, None],
                                        "volume": [1000, 0],
                                    }
                                ]
                            },
                        }
                    ]
                }
            }
        )
        self.assertEqual(len(yahoo), 1)
        self.assertEqual(yahoo[0].close, 101)

        alpaca = parse_alpaca_bars(
            {"bars": {"MU": [{"t": "2026-12-11T21:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 10}]}},
            "MU",
        )
        self.assertEqual(alpaca[0].close, 2)
        polygon = parse_polygon_bars(
            {"results": [{"t": 1797000000000, "o": 1, "h": 2, "l": 1, "c": 2, "v": 10}]}
        )
        self.assertEqual(polygon[0].close, 2)

    def test_alert_dedupe_and_daily_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "radar.db")
            event = Event(
                source="test",
                source_type="news",
                title="Nvidia raises guidance after record revenue",
                published_at=iso(utcnow()),
                entities=["NVDA"],
                credibility=0.9,
                surprise=0.9,
                priced_in=0.2,
                direction=1,
            )
            inserted, score = store.upsert_event(event)
            self.assertTrue(inserted)
            should, _reason, cluster = alert_decision(event, score, store, min_score=40)
            self.assertTrue(should)
            dispatch_alert(build_alert(event, score, cluster), store)
            should, reason, _cluster = alert_decision(event, score, store, min_score=40)
            self.assertFalse(should)
            self.assertIn("already alerted", reason)

            duplicate = Event(
                source="other",
                source_type="news",
                title="Nvidia raises guidance after record revenue",
                url="https://example.com/other",
                published_at=iso(utcnow()),
                entities=["NVDA"],
                credibility=0.9,
                surprise=0.9,
                priced_in=0.2,
                direction=1,
            )
            _inserted, dup_score = store.upsert_event(duplicate)
            self.assertEqual(alert_cluster_key(event), alert_cluster_key(duplicate))
            should, reason, _cluster = alert_decision(duplicate, dup_score, store, min_score=40)
            self.assertFalse(should)
            self.assertIn("cooldown", reason)

            report = render_daily_report(store, min_score=40)
            self.assertIn("Event Radar Daily Report", report)
            self.assertIn("Alerts sent: 1", report)
            store.close()

    def test_positioning_parsers(self):
        options = parse_nasdaq_option_chain(
            {
                "data": {
                    "lastTrade": "LAST TRADE: $100",
                    "table": {
                        "rows": [
                            {"expirygroup": "December 18, 2026"},
                            {
                                "strike": "100.00",
                                "c_Bid": "2.00",
                                "c_Ask": "2.20",
                                "c_Last": "2.10",
                                "c_Volume": "1000",
                                "c_Openinterest": "100",
                                "p_Bid": "1.00",
                                "p_Ask": "1.20",
                                "p_Last": "1.10",
                                "p_Volume": "500",
                                "p_Openinterest": "1000",
                            },
                        ]
                    },
                }
            },
            "MU",
        )
        self.assertEqual(options["summary"]["put_call_volume_ratio"], 0.5)
        self.assertEqual(options["summary"]["unusual_volume_oi"][0]["side"], "call")

        short = parse_nasdaq_short_interest(
            {
                "data": {
                    "shortInterestTable": {
                        "rows": [
                            {
                                "settlementDate": "11/30/2026",
                                "interest": "24,000,000",
                                "avgDailyShareVolume": "12,000,000",
                                "daysToCover": 1,
                            },
                            {
                                "settlementDate": "11/13/2026",
                                "interest": "20,000,000",
                                "avgDailyShareVolume": "10,000,000",
                                "daysToCover": 1,
                            },
                        ]
                    }
                }
            },
            "MU",
        )
        self.assertEqual(short["summary"]["days_to_cover_computed"], 2.0)
        self.assertEqual(short["summary"]["change_pct"], 20.0)

        finra = parse_finra_short_volume(
            "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"
            "20261211|MU|600|0|1000|Q\n",
            "MU",
            date(2026, 12, 11),
        )
        self.assertEqual(finra["summary"]["short_volume_ratio"], 0.6)

    def test_validation_registry_gates_and_multiple_testing(self):
        experiment = register_experiment(
            family="event-ticket",
            name="pullback-reclaim-v1",
            hypothesis="Pullback reclaim after event has positive expectancy",
            strategy="event ticket",
            point_in_time=True,
            costs_included=True,
            kill_criteria="Kill if OOS expectancy <= 0 after 30 trades",
        )
        weak = metrics_from_r([1.5, -1, 1.5, -1], trial_count=20)
        self.assertFalse(weak["passes_multiple_testing"])
        self.assertGreater(weak["required_t_for_family_alpha_0_05"], 1.96)

        series = [0.8, -0.4] * 30
        run = make_run(
            experiment,
            series,
            trial_count=1,
            perturbation={"a": 0.2, "b": 0.1, "c": -0.05, "d": 0.15, "e": 0.12},
        )
        self.assertEqual(run["metrics"]["trades"], 60)
        self.assertTrue(run["walk_forward_folds"])
        self.assertGreater(run["oos_expectancy_r"], 0)

        folds = walk_forward_folds(series, folds=4)
        self.assertEqual(len(folds), 4)
        self.assertTrue(all(fold["test_n"] > 0 for fold in folds))

        blocked = make_run(
            {**experiment, "costs_included": False}, [1.5, -1], trial_count=1
        )
        self.assertFalse(blocked["gates"]["promotable"])
        self.assertTrue(
            any("costs" in blocker for blocker in blocked["gates"]["blockers"])
        )

    def test_attention_radar_velocity_and_market_heat(self):
        now = utcnow()
        events = []
        # Normally-quiet name: 3 fresh mentions from 3 sources, no baseline.
        for i, source in enumerate(["Exchange", "News wire", "X webhook"]):
            events.append(
                Event(
                    source=source,
                    title=f"HOT listing event {i}",
                    published_at=iso(now - timedelta(minutes=30 + i)),
                    entities=["HOT"],
                    credibility=0.9,
                    surprise=0.8,
                )
            )
        # Perennial name: mentioned at the same rate in baseline and recent.
        for hours_ago in (1, 7, 13, 19, 25, 31, 37, 43):
            events.append(
                Event(
                    source="News wire",
                    title="BTC routine mention",
                    published_at=iso(now - timedelta(hours=hours_ago)),
                    entities=["BTC"],
                    credibility=0.6,
                    surprise=0.3,
                )
            )
        attention = event_attention(events, now=now)
        self.assertGreater(attention["HOT"]["total"], attention["BTC"]["total"])
        self.assertGreaterEqual(attention["HOT"]["velocity_ratio"], 2.0)
        self.assertEqual(attention["HOT"]["distinct_sources"], 3)

        meta = {"universe": [{"name": "HOT"}, {"name": "DEAD", "isDelisted": True}]}
        contexts = [
            {
                "markPx": "2.0",
                "prevDayPx": "1.6",
                "openInterest": "1000000",
                "dayNtlVlm": "6000000",
                "funding": "0.001",
            },
            {"markPx": "1", "prevDayPx": "1", "openInterest": "1", "dayNtlVlm": "1", "funding": "0"},
        ]
        rows = parse_hyperliquid_contexts(meta, contexts)
        self.assertEqual([r["symbol"] for r in rows], ["HOT"])  # delisted excluded
        self.assertAlmostEqual(rows[0]["turnover"], 3.0)
        self.assertGreater(market_heat(rows[0])["total"], 20.0)

        ranked = build_attention(
            events,
            market_rows=rows,
            previous_market={"HOT": {"open_interest_notional": 1_000_000.0}},
            now=now,
        )
        self.assertEqual(ranked[0]["symbol"], "HOT")
        self.assertAlmostEqual(ranked[0]["oi_change_pct"], 1.0)
        # BTC has events but no market row: flagged unknown, not zeroed out.
        btc = next(r for r in ranked if r["symbol"] == "BTC")
        self.assertTrue(any("market" in u for u in btc["unknowns"]))
        self.assertIn("not a trade recommendation", render_attention(ranked))

    def test_aoying_score_buckets_and_blockers(self):
        now = utcnow()
        hot = Event(
            source="Exchange",
            source_type="exchange_announcement",
            title="HOT listing approval raises guidance",
            published_at=iso(now - timedelta(minutes=20)),
            entities=["BTC"],
            credibility=0.95,
            surprise=0.9,
            priced_in=0.2,
            positioning=-0.7,
            direction=1,
        )
        scored = aoying_score(
            hot,
            attention_row={"combined": 80, "market_heat": {"total": 30}},
            regime={"label": "risk_on", "fit": 0.9},
            now=now,
        )
        self.assertEqual(scored["bucket"], "ticket_candidate")
        self.assertEqual(scored["persistence"], "sustainable")
        self.assertFalse(scored["blockers"])

        priced = Event(
            source="News",
            title="BTC surge record revenue",
            published_at=iso(now - timedelta(minutes=20)),
            entities=["BTC"],
            credibility=0.8,
            surprise=0.8,
            priced_in=0.9,
            positioning=0.8,
            direction=1,
        )
        priced_scored = aoying_score(
            priced,
            attention_row={"combined": 80, "market_heat": {"total": 30}},
            now=now,
        )
        self.assertIn("likely priced in; chasing has poor payoff", priced_scored["blockers"])
        self.assertNotEqual(priced_scored["bucket"], "ticket_candidate")

        ranked = rank_aoying_events([priced, hot], [], now=now)
        self.assertEqual(ranked[0]["title"], hot.title)

    def test_transmission_graph_signs_and_second_order_discovery(self):
        graph = transmission_graph(["CPI"], direction=1, max_depth=2)
        qqq = next(row for row in graph if row["symbol"] == "QQQ")
        self.assertEqual(qqq["implied_direction"], -1)
        self.assertEqual(qqq["order"], "first_order")

        rows = discover_second_order(
            ["NVDA"],
            direction=1,
            attention_rows=[
                {"symbol": "NVDA", "combined": 90, "market": {"price_change_24h": 0.18}},
                {"symbol": "MU", "combined": 30, "market": {"price_change_24h": 0.01}},
            ],
            limit=10,
        )
        symbols = [row["symbol"] for row in rows]
        self.assertIn("MU", symbols)
        self.assertIn("SNDK", symbols)  # second order via MU/memory chain
        nvda = next(row for row in rows if row["symbol"] == "NVDA")
        self.assertEqual(nvda["state"], "already_hot")
        mu = next(row for row in rows if row["symbol"] == "MU")
        self.assertEqual(mu["state"], "attention_forming")
        self.assertGreater(mu["discovery_score"], 0)

    def test_regime_classifier_labels_and_sizing(self):
        def rows(change, volume=2_000_000_000, turnover=1.2, funding=0.11):
            return [
                {
                    "symbol": symbol,
                    "price_change_24h": change,
                    "day_volume": volume / 6,
                    "open_interest_notional": volume / 6 / turnover,
                    "turnover": turnover,
                    "funding_annualized": funding,
                }
                for symbol in ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE"]
            ]

        risk_on = classify_regime(rows(0.04), {"QQQ": 0.015, "SPY": 0.01, "SMH": 0.02, "TLT": 0.002})
        self.assertIn(risk_on["label"], {"risk_on_trend", "risk_on_range"})
        self.assertGreater(risk_on["fit"], 0.5)
        self.assertGreater(risk_on["size_multiplier"], 0)

        stress = classify_regime(rows(-0.06, volume=20_000_000, turnover=0.1), {"QQQ": -0.02})
        self.assertEqual(stress["label"], "liquidity_stress")
        self.assertEqual(stress["size_multiplier"], 0.0)

        crowded = classify_regime(rows(0.05, funding=0.8), {"QQQ": 0.015})
        self.assertEqual(crowded["label"], "euphoric_crowded")
        self.assertGreater(crowded["crowding"], 0.7)

    def test_equity_volume_heat(self):
        bars = [
            PriceBar("2026-12-10T14:30:00Z", 100, 101, 99, 100, 1000),
            PriceBar("2026-12-11T14:30:00Z", 100, 102, 99, 101, 1000),
            PriceBar("2026-12-12T14:30:00Z", 101, 110, 100, 108, 4000),
        ]
        row = parse_equity_bars("NVDA", bars)
        self.assertEqual(row["asset_type"], "equity")
        self.assertAlmostEqual(row["volume_ratio"], 4.0)
        self.assertGreater(market_heat(row)["total"], 20)
        ranked = build_attention([], market_rows=[row], limit=5)
        self.assertEqual(ranked[0]["symbol"], "NVDA")
        self.assertIn("volume ratio", render_attention(ranked))

    def test_crowded_forced_flow_labels(self):
        short_crowded = analyze_crypto(
            {
                "symbol": "BABY",
                "funding_annualized": -8.0,
                "turnover": 2.9,
                "price_change_24h": -0.11,
                "day_volume": 1_300_000,
            }
        )
        self.assertEqual(short_crowded["label"], "crowded_short")
        self.assertGreater(short_crowded["trap_score"], 70)

        squeeze = analyze_equity(
            "XYZ",
            {"volume_ratio": 2.0, "price_change_24h": 0.06},
            {
                "short_interest": {
                    "summary": {"days_to_cover_computed": 4.0, "change_pct": 10.0}
                },
                "options": {
                    "summary": {
                        "put_call_volume_ratio": 0.5,
                        "put_call_oi_ratio": 0.8,
                        "call_premium_proxy": 10_000_000,
                        "put_premium_proxy": 2_000_000,
                    }
                },
            },
        )
        self.assertEqual(squeeze["label"], "short_squeeze_fuel")
        self.assertIn("buyer/seller", " ".join(squeeze["unknowns"]))

    def test_auto_draft_levels_stay_research_only(self):
        bars = [
            PriceBar(f"2026-12-12T14:{minute:02d}:00Z", 100, 101, 99, 100, 1000)
            for minute in range(30)
        ]
        levels = propose_levels(bars, "long")
        self.assertLess(levels["invalidation"], levels["trigger"])
        self.assertGreater(levels["target"], levels["trigger"])
        self.assertAlmostEqual(
            (levels["target"] - levels["trigger"])
            / (levels["trigger"] - levels["invalidation"]),
            2.0,
        )
        event = Event(
            title="NVDA raises guidance",
            body="",
            source="test",
            source_type="manual",
            url="",
            published_at="2026-12-12T14:00:00Z",
            observed_at="2026-12-12T14:01:00Z",
            entities=["NVDA"],
            direction=1,
            credibility=0.9,
            surprise=0.8,
            priced_in=0.2,
            positioning=0.2,
        )
        from event_radar.scoring import score_event

        ticket, meta = draft_ticket(
            event,
            score_event(event),
            symbol="NVDA",
            side="long",
            bars=bars,
            regime={"label": "risk_on_range", "fit": 0.41, "size_multiplier": 0.4},
            equity=100_000,
            risk_pct=0.25,
        )
        self.assertEqual(ticket.status, "draft_research")
        self.assertAlmostEqual(meta["effective_risk_pct"], 0.1)
        self.assertIn("mechanical", " ".join(meta["human_blockers"]))

    def test_aoying_daily_integrates_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = EventStore(Path(tmp) / "radar.db")
            try:
                data = build_aoying_daily(store, crypto_rows=[], market_rows=[])
                text = render_aoying_daily(data)
            finally:
                store.close()
        self.assertIn("Action queue", text)
        self.assertIn("Regime / liquidity", text)
        self.assertIn("Crowded / forced flow", text)
        self.assertIn("no ticket candidate", text)

    def test_preflight_blocks_bad_ticket_and_passes_clean_one(self):
        from event_radar.models import Ticket

        bad = Ticket(
            event_id="e1",
            symbol="NVDA",
            side="long",
            thesis="AUTO-DRAFT test",
            forced_flow="test",
            trigger=100,
            invalidation=97,
            target=103,
            max_risk_pct=0.25,
            unknowns=["mechanical placeholder"],
        )
        blocked = preflight_ticket(
            bad,
            current_price=110,
            regime={"label": "liquidity_stress", "fit": 0.1, "size_multiplier": 0},
            aoying={"total": 30, "bucket": "ignore"},
            crowded={"label": "crowded_long", "side": "long", "trap_score": 90},
            daily_loss_pct=1.5,
        )
        self.assertEqual(blocked["verdict"], "BLOCK")
        self.assertGreaterEqual(len(blocked["blocks"]), 4)

        clean = Ticket(
            event_id="e2",
            symbol="NVDA",
            side="long",
            thesis="human thesis",
            forced_flow="forced cover",
            trigger=100,
            invalidation=97,
            target=107,
            max_risk_pct=0.25,
            expires_at="2099-01-01T00:00:00Z",
        )
        passed = preflight_ticket(
            clean,
            current_price=100.2,
            regime={"label": "risk_on_trend", "fit": 0.8, "size_multiplier": 1.0},
            aoying={"total": 75, "bucket": "ticket_candidate"},
            crowded={"label": "not_crowded", "side": "neutral", "trap_score": 10},
            equity=100_000,
        )
        self.assertEqual(passed["verdict"], "PASS")
        self.assertEqual(passed["sizing"]["effective_risk_pct"], 0.25)

    def test_derivatives_liquidation_and_basis(self):
        payload = {
            "data": [
                {
                    "details": [
                        {"posSide": "long", "sz": "1000", "bkPx": "50000", "ts": "1000"},
                        {"posSide": "short", "sz": "100", "bkPx": "50000", "ts": "2000"},
                    ]
                }
            ]
        }
        liq = parse_okx_liquidations(payload, ct_val=0.01)
        self.assertEqual(liq["long_notional"], 500_000)
        self.assertEqual(liq["short_notional"], 50_000)
        result = analyze_derivatives(
            "BTC",
            {"basis_bps": -40, "open_interest_notional": 2_000_000_000},
            {
                "basis_bps": -20,
                "open_interest_usd": 1_500_000_000,
                "liquidations": {
                    **liq,
                    "total_notional": 2_000_000,
                    "imbalance": 0.8,
                },
            },
        )
        self.assertIn("basis_discount_extreme", result["labels"])
        self.assertIn("long_liquidation_cascade", result["labels"])
        self.assertGreater(result["cascade_score"], 45)

    def test_x_api_payload_events(self):
        payload = {
            "data": [
                {
                    "id": "123",
                    "author_id": "9",
                    "text": "$NVDA raises guidance after record revenue",
                    "created_at": "2026-12-12T18:00:00Z",
                    "public_metrics": {"like_count": 10},
                    "entities": {"cashtags": [{"tag": "NVDA"}]},
                }
            ],
            "includes": {"users": [{"id": "9", "username": "example"}]},
            "meta": {"newest_id": "123"},
        }
        events = events_from_x_payload(payload)
        self.assertEqual(len(events), 1)
        self.assertIn("NVDA", events[0].entities)
        self.assertEqual(events[0].direction, 1)
        self.assertEqual(newest_id(payload), "123")

    def test_x_oauth_pkce_url(self):
        verifier, challenge = pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertNotIn("=", challenge)
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "pending.json"
            auth = build_authorize_url(
                client_id="client123",
                redirect_uri="http://127.0.0.1:8765/callback",
                pending_path=pending,
            )
            self.assertIn("code_challenge_method=S256", auth["url"])
            self.assertIn("follows.read", auth["url"])
            self.assertIn("offline.access", auth["url"])
            self.assertTrue(pending.exists())

    def test_position_size_caps_notional(self):
        sizing = size_position(100000, 1.0, 100, 99.9, max_notional_pct=20)
        self.assertEqual(sizing["notional"], 20000.0)
        self.assertEqual(sizing["capped_by_notional"], 1.0)

    def test_risk_budget_defaults_and_validation(self):
        budget = load_risk_budget()
        self.assertEqual(budget["base_ticket_risk_pct"], 0.25)
        self.assertEqual(budget["max_ticket_risk_pct"], 0.5)
        self.assertEqual(validate_risk_budget(budget), [])
        bad = dict(budget, base_ticket_risk_pct=2.0)
        self.assertTrue(validate_risk_budget(bad))


    def test_sample_library_process_pending_and_closed(self):
        base = dict(event_id="e1", symbol="NVDA", side="long", thesis="t", forced_flow="f",
                    trigger=100.0, invalidation=97.0, target=106.0,
                    evidence=["x"], unknowns=["y"])
        process_ticket = Ticket(**base)
        pending_ticket = Ticket(**{**base, "symbol": "COIN", "expires_at": "2020-01-01T00:00:00Z"})
        closed_ticket = Ticket(**{**base, "symbol": "BTC"})
        outcomes = [
            build_outcome(process_ticket, "not_triggered", reason="pass line", lesson="discipline"),
            build_outcome(closed_ticket, "closed", entry_time="2026-01-01T00:00:00Z",
                          entry_price=100.0, exit_time="2026-01-02T00:00:00Z", exit_price=106.0,
                          quantity=10, fees=5.0, exit_reason="target", lesson="held",
                          mfe_r=2.2, mae_r=-0.3),
        ]
        samples = build_samples([process_ticket, pending_ticket, closed_ticket], outcomes)
        summary = summarize_samples(samples)
        self.assertEqual(summary["kind_counts"], {"process": 1, "pending": 1, "trade": 1})
        self.assertEqual(summary["eligible_closed"], 1)
        self.assertEqual(summary["pending"][0]["pending_reason"], "expired_without_outcome")
        closed = [s for s in samples if s["kind"] == "trade"][0]
        self.assertTrue(closed["eligible_for_validation"])
        self.assertTrue(closed["costs_recorded"])
        self.assertEqual(closed["missing_fields"], [])
        self.assertIn("NVDA", export_jsonl(samples))
        self.assertIn("sample_id", export_csv(samples))


    def test_default_x_watchlist_and_credibility(self):
        self.assertEqual(len(DEFAULT_WATCH_ACCOUNTS), 18)
        self.assertIn("thankUcrypto", DEFAULT_WATCH_ACCOUNTS)
        self.assertEqual(load_accounts("/nonexistent/x_accounts.json"), DEFAULT_WATCH_ACCOUNTS)
        cred = load_author_credibility("/nonexistent/author.json")
        self.assertGreater(cred["federalreserve"], cred["thankucrypto"])
        for handle in DEFAULT_WATCH_ACCOUNTS:
            self.assertIn(handle.lower(), cred)


if __name__ == "__main__":
    unittest.main()
