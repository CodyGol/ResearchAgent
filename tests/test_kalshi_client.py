"""Kalshi moneyline parsing. No network."""

from services.nba.kalshi_client import parse_nba_books, quote_for

MARKETS = [
    {
        "ticker": "KXNBAGAME-26DEC15SASCLE-SAS",
        "yes_bid_dollars": "0.3700",
        "yes_ask_dollars": "0.3900",
        "last_price_dollars": "0.3800",
        "volume_fp": "10.2",
    },
    {
        "ticker": "KXNBAGAME-26DEC15SASCLE-CLE",
        "yes_bid": 64,
        "yes_ask": 66,
        "last_price": 65,
        "volume": 20,
    },
    {
        "ticker": "KXNBAGAME-26DEC18SASCLE-CLE",
        "yes_ask_dollars": "0.5000",
    },
    {"ticker": "KXNBASPREAD-26DEC15SACLE-CLE", "yes_ask": 40},
]


def test_books_map_cents_onto_the_slate_date_and_ignore_another_day() -> None:
    books = parse_nba_books(MARKETS)
    tonight = quote_for(books, "SA", "CLE", "2026-12-15")
    assert tonight["kalshi_away_ticker"] == "KXNBAGAME-26DEC15SASCLE-SAS"
    assert tonight["kalshi_away_bid"] == 37
    assert tonight["kalshi_away_ask"] == 39
    assert tonight["kalshi_home_bid"] == 64
    assert tonight["kalshi_home_ask"] == 66
    assert tonight["kalshi_volume"] == 30
    assert tonight["kalshi_open_interest"] is None
    later = quote_for(books, "SAS", "CLE", "2026-12-18")
    assert later["kalshi_home_ask"] == 50
    assert later["kalshi_away_ask"] is None
    assert quote_for(books, "SAS", "CLE", "2026-12-16") == {}
    assert quote_for(books, "SAS", "CLE", None) == {}


def test_fixed_point_volume_and_open_interest_beat_the_legacy_numbers() -> None:
    books = parse_nba_books(
        [
            {
                "ticker": "KXNBAGAME-26DEC15SASCLE-SAS",
                "yes_ask": 37,
                "volume_fp": "33896.00",
                "volume": 1,
                "open_interest_fp": "12.6",
                "open_interest": 99,
            },
            {
                "ticker": "KXNBAGAME-26DEC15SASCLE-CLE",
                "yes_ask": 64,
                "volume_fp": "nope",
                "volume": 4,
                "open_interest_fp": "",
                "open_interest": "2.4",
            },
        ]
    )
    quote = quote_for(books, "SAS", "CLE", "2026-12-15")
    assert quote["kalshi_volume"] == 33900
    assert quote["kalshi_open_interest"] == 15
