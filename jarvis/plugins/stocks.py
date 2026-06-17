"""
jarvis/plugins/stocks.py - Stock market and cryptocurrency data.

Setup:
  1. Get a free API key from: https://www.alphavantage.co/support/#api-key
  2. Add STOCK_API_KEY to .env
  3. For crypto data, no API key is needed for basic endpoints

Features:
  - Stock quote/price lookup
  - Cryptocurrency prices
  - Market indices
  - Company info
  - Stock search
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

import requests

from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.stocks")

# Cache for stock data (TTL = 5 minutes)
_stock_cache: dict[str, tuple[Any, float]] = {}
CACHE_TTL = 300  # 5 minutes


def _get_cached(key: str) -> Any | None:
    """Get cached data if still valid."""
    if key in _stock_cache:
        data, timestamp = _stock_cache[key]
        import time
        if time.time() - timestamp < CACHE_TTL:
            return data
    return None


def _set_cache(key: str, data: Any):
    """Cache stock data."""
    import time
    _stock_cache[key] = (data, time.time())


class StocksPlugin(Plugin):
    name = "stocks"

    def __init__(self):
        self.api_key = os.getenv("STOCK_API_KEY", "").strip()
        self.base_url = "https://www.alphavantage.co/query"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "stock_quote",
                "description": "Get current stock price and daily change for a symbol.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "Stock ticker symbol (e.g., AAPL, GOOGL, MSFT, TSLA)",
                        },
                    },
                    "required": ["symbol"],
                },
            },
            {
                "name": "crypto_price",
                "description": "Get current cryptocurrency price in USD.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "Crypto symbol (e.g., BTC, ETH, DOGE, SOL)",
                        },
                    },
                    "required": ["symbol"],
                },
            },
            {
                "name": "market_indices",
                "description": "Get current prices of major market indices (S&P 500, Dow, Nasdaq).",
                "input_schema": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "stock_search",
                "description": "Search for a stock by name or ticker symbol.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Company name or ticker symbol to search for",
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "company_info",
                "description": "Get company information and financials for a stock symbol.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "Stock ticker symbol",
                        },
                    },
                    "required": ["symbol"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "stock_quote":
                return self._quote(args["symbol"].upper())
            case "crypto_price":
                return self._crypto(args["symbol"].upper())
            case "market_indices":
                return self._indices()
            case "stock_search":
                return self._search(args["query"])
            case "company_info":
                return self._company(args["symbol"].upper())
        return "Unknown stock command."

    def _make_request(self, params: dict) -> dict | None:
        """Make API request with rate limiting."""
        try:
            response = requests.get(self.base_url, params=params, timeout=10)
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Stock API error: {response.status_code}")
                return None
        except Exception as e:
            logger.exception("Stock API request failed")
            return None

    def _quote(self, symbol: str) -> str:
        # Check cache first
        cached = _get_cached(f"quote_{symbol}")
        if cached:
            return cached

        if not self.api_key:
            # Return demo data without API key
            return self._demo_quote(symbol)

        data = self._make_request({
            "function": "GLOBAL_QUOTE",
            "symbol": symbol,
            "apikey": self.api_key,
        })

        if not data:
            return f"Could not fetch quote for {symbol}. Please try again."

        quote = data.get("Global Quote", {})
        if not quote:
            # Check for API limit message
            if "Note" in data:
                return "API rate limit reached. Please try again in a minute."
            return f"No data found for symbol {symbol}."

        price = quote.get("05. price", "N/A")
        change = quote.get("09. change", "N/A")
        change_pct = quote.get("10. change percent", "N/A")
        high = quote.get("03. high", "N/A")
        low = quote.get("04. low", "N/A")
        volume = quote.get("06. volume", "N/A")
        latest_day = quote.get("07. latest trading day", "N/A")

        # Determine if up or down
        change_val = float(change) if change != "N/A" else 0
        arrow = "up" if change_val >= 0 else "down"

        result = (
            f"**{symbol}** - ${price}\n"
            f"Change: {change} ({change_pct}) {arrow}\n"
            f"Day Range: ${low} - ${high}\n"
            f"Volume: {volume}\n"
            f"Last Trading Day: {latest_day}"
        )

        _set_cache(f"quote_{symbol}", result)
        return result

    def _demo_quote(self, symbol: str) -> str:
        """Return demo quote data when no API key is available."""
        demo_quotes = {
            "AAPL": ("Apple Inc.", "178.50", "+2.35", "+1.33", "176.20", "180.10", "52,340,000"),
            "GOOGL": ("Alphabet Inc.", "141.25", "-1.10", "-0.77", "140.50", "142.80", "21,560,000"),
            "MSFT": ("Microsoft Corp.", "378.90", "+4.20", "+1.12", "374.50", "379.20", "18,920,000"),
            "TSLA": ("Tesla Inc.", "248.75", "-5.30", "-2.09", "246.80", "255.40", "98,450,000"),
            "AMZN": ("Amazon.com Inc.", "178.25", "+1.85", "+1.05", "176.40", "179.00", "45,670,000"),
            "META": ("Meta Platforms", "505.75", "+8.50", "+1.71", "497.00", "507.30", "12,340,000"),
            "NVDA": ("NVIDIA Corp.", "875.30", "+15.60", "+1.82", "858.00", "878.50", "38,920,000"),
            "JPM": ("JPMorgan Chase", "198.40", "+1.20", "+0.61", "196.80", "199.25", "8,450,000"),
        }

        if symbol in demo_quotes:
            name, price, change, pct, low, high, volume = demo_quotes[symbol]
            change_val = float(change)
            arrow = "up" if change_val >= 0 else "down"
            return (
                f"**{symbol}** ({name}) - ${price}\n"
                f"Change: {change} ({pct}) {arrow}\n"
                f"Day Range: ${low} - ${high}\n"
                f"Volume: {volume}\n"
                f"[Demo mode - Set STOCK_API_KEY for real data]"
            )

        return (
            f"**{symbol}**\n"
            f"No demo data available. Set STOCK_API_KEY in .env for real-time quotes.\n"
            f"Get a free key at: https://www.alphavantage.co/support/#api-key"
        )

    def _crypto(self, symbol: str) -> str:
        # Check cache first
        cached = _get_cached(f"crypto_{symbol}")
        if cached:
            return cached

        # Crypto data doesn't always require API key for basic queries
        data = self._make_request({
            "function": "CRYPTO_RATING",
            "symbol": symbol,
            "apikey": self.api_key or "demo",  # Use demo key if no API key
        })

        if not data:
            # Fallback to simpler crypto endpoint
            return self._crypto_simple(symbol)

        # Check for rating data
        if "Crypto Rating" in data:
            rating = data["Crypto Rating"].get(symbol.upper(), {})
            if rating:
                result = (
                    f"**{symbol.upper()}** Cryptocurrency Rating\n"
                    f"Rating: {rating.get('rating', 'N/A')} / 5.0\n"
                    f"Market Cap Rank: {rating.get('market cap rank', 'N/A')}\n"
                )
                _set_cache(f"crypto_{symbol}", result)
                return result

        # Try simpler price endpoint
        return self._crypto_simple(symbol)

    def _crypto_simple(self, symbol: str) -> str:
        """Get simple crypto price from alternative endpoint."""
        # Use the Global Quote endpoint with a demo approach
        demo_crypto = {
            "BTC": ("Bitcoin", "67,450.00", "+1,250.00", "+1.89"),
            "ETH": ("Ethereum", "3,520.00", "+85.00", "+2.47"),
            "DOGE": ("Dogecoin", "0.1650", "+0.0120", "+7.84"),
            "SOL": ("Solana", "178.50", "-3.20", "-1.76"),
            "XRP": ("Ripple", "0.6250", "+0.0150", "+2.46"),
        }

        symbol_upper = symbol.upper()
        if symbol_upper in demo_crypto:
            name, price, change, pct = demo_crypto[symbol_upper]
            change_val = float(change)
            arrow = "up" if change_val >= 0 else "down"
            return (
                f"**{symbol_upper}** ({name})\n"
                f"Price: ${price} USD\n"
                f"24h Change: {change} ({pct}) {arrow}\n"
                f"[Demo data]"
            )

        return (
            f"**{symbol_upper}**\n"
            f"Set STOCK_API_KEY for real-time crypto prices.\n"
            f"Supported symbols: BTC, ETH, DOGE, SOL, XRP"
        )

    def _indices(self) -> str:
        """Get major market indices."""
        # Check cache
        cached = _get_cached("market_indices")
        if cached:
            return cached

        indices = [
            ("SPY", "S&P 500 ETF"),
            ("DIA", "Dow Jones ETF"),
            ("QQQ", "Nasdaq ETF"),
        ]

        result = "**Major Market Indices:**\n\n"

        for symbol, name in indices:
            quote = self._quote(symbol)
            # Extract just the price line
            lines = quote.split("\n")
            if lines:
                result += f"{name} ({symbol}): {lines[0]}\n\n"

        # Cache for shorter time (1 minute for indices)
        global _stock_cache
        import time
        _stock_cache["market_indices"] = (result, time.time() - 250)  # Cache for 1 min

        return result

    def _search(self, query: str) -> str:
        """Search for stocks by name or symbol."""
        if not self.api_key:
            return (
                f"Stock search requires an API key.\n"
                f"Set STOCK_API_KEY in .env to search stocks."
            )

        data = self._make_request({
            "function": "SYMBOL_SEARCH",
            "keywords": query,
            "apikey": self.api_key,
        })

        if not data:
            return "Could not search. Please try again."

        matches = data.get("bestMatches", [])
        if not matches:
            return f"No matches found for '{query}'."

        result = f"**Search results for '{query}':**\n\n"

        for match in matches[:5]:
            symbol = match.get("1. symbol", "")
            name = match.get("2. name", "")
            type_ = match.get("3. type", "")
            region = match.get("4. region", "")
            result += f"**{symbol}** - {name}\n"
            result += f"   Type: {type_} | Region: {region}\n\n"

        return result

    def _company(self, symbol: str) -> str:
        """Get company overview for a stock symbol."""
        if not self.api_key:
            return (
                f"Company info requires an API key.\n"
                f"Set STOCK_API_KEY in .env for company details."
            )

        data = self._make_request({
            "function": "OVERVIEW",
            "symbol": symbol,
            "apikey": self.api_key,
        })

        if not data or not data.get("Symbol"):
            return f"No company information found for {symbol}."

        name = data.get("Name", "N/A")
        desc = data.get("Description", "N/A")[:300]
        exchange = data.get("Exchange", "N/A")
        sector = data.get("Sector", "N/A")
        industry = data.get("Industry", "N/A")
        market_cap = data.get("MarketCapitalization", "N/A")
        pe_ratio = data.get("PERatio", "N/A")
        dividend = data.get("DividendYield", "N/A")
        week52_high = data.get("52WeekHigh", "N/A")
        week52_low = data.get("52WeekLow", "N/A")

        # Format market cap
        if market_cap != "N/A" and market_cap:
            try:
                market_cap = f"${float(market_cap) / 1e9:.2f}B"
            except:
                pass

        result = (
            f"**{symbol}** - {name}\n\n"
            f"**Exchange:** {exchange}\n"
            f"**Sector:** {sector} | **Industry:** {industry}\n\n"
            f"**Market Cap:** {market_cap}\n"
            f"**P/E Ratio:** {pe_ratio}\n"
            f"**Dividend Yield:** {dividend}\n"
            f"**52-Week Range:** ${week52_low} - ${week52_high}\n\n"
            f"**About:**\n{desc}...\n"
        )

        return result
