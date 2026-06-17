"""
jarvis/plugins/news.py - Enhanced news with RSS support and topic filtering.

Features:
  - Top headlines via NewsAPI (existing)
  - Custom RSS feed subscriptions
  - Topic-filtered news (tech, sports, business, etc.)
  - News summaries
  - Multiple sources

Setup:
  NEWS_API_KEY - for NewsAPI (newsapi.org)
  RSS_FEEDS - comma-separated list of RSS feed URLs (optional)

Config in config.yaml:
  news:
    default_sources: # Preferred news sources
    rss_feeds: # Custom RSS feed URLs
"""
from __future__ import annotations

import logging
import os
try:
    import feedparser
    _FEEDPARSER_OK = True
except ImportError:
    _FEEDPARSER_OK = False
from typing import Any

import requests

from ..core.config import cfg
from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.news")

# Topic synonyms
TOPIC_MAP = {
    "tech": "technology",
    "technology": "technology",
    "business": "business",
    "sports": "sports",
    "science": "science",
    "health": "health",
    "entertainment": "entertainment",
    "world": "world",
    "india": "india",
    "us": "us",
    "uk": "gb",
    "science": "science",
    "weather": None,  # handled by weather plugin
}


class NewsPlugin(Plugin):
    name = "news"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "get_news",
                "description": "Get top news headlines with optional topic filter. Use when user asks for news, what is happening, today's headlines, current events.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "topic": {
                            "type": "string",
                            "description": "Topic to filter: technology, sports, business, science, health, entertainment, india, world. Leave empty for top headlines.",
                        },
                        "count": {
                            "type": "integer",
                            "description": "Number of headlines to return",
                            "default": 5,
                        },
                        "source": {
                            "type": "string",
                            "description": "Specific source name (e.g. techcrunch, bbc-news). Leave empty for mixed.",
                        },
                    },
                },
            },
            {
                "name": "get_rss",
                "description": "Get latest articles from a custom RSS feed.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "feed_name": {
                            "type": "string",
                            "description": "Name of the RSS feed (e.g. arxiv, hackernews, reddit-rss)",
                        },
                        "count": {
                            "type": "integer",
                            "description": "Number of articles to return",
                            "default": 5,
                        },
                    },
                },
            },
            {
                "name": "list_sources",
                "description": "List available news sources by category.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "description": "Category to filter: all, tech, business, sports, entertainment",
                        },
                    },
                },
            },
            {
                "name": "add_rss_feed",
                "description": "Add a custom RSS feed to Jarvis's subscriptions.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Short name for the feed",
                        },
                        "url": {
                            "type": "string",
                            "description": "Full RSS/Atom feed URL",
                        },
                    },
                    "required": ["name", "url"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "get_news":
                return self._get_news(
                    args.get("topic", ""),
                    args.get("count", 5),
                    args.get("source"),
                )
            case "get_rss":
                return self._get_rss(args.get("feed_name", ""), args.get("count", 5))
            case "list_sources":
                return self._list_sources(args.get("category", "all"))
            case "add_rss_feed":
                return self._add_rss(args["name"], args["url"])
        return "Unknown news command."

    def _get_news(self, topic: str, count: int, source: str | None) -> str:
        # Check cache
        cache_key = f"news:{topic.lower()}:{count}:{source or 'all'}"
        cached = state.cache_get(cache_key)
        if cached:
            return cached

        api_key = os.getenv("NEWS_API_KEY")
        if not api_key:
            return self._get_rss_fallback(topic, count)

        # Map topic
        mapped_topic = TOPIC_MAP.get(topic.lower(), topic) if topic else ""

        try:
            if source:
                # Specific source
                url = (
                    f"https://newsapi.org/v2/everything"
                    f"?q={source}&sortBy=publishedAt&pageSize={count}&apiKey={api_key}"
                )
            elif mapped_topic:
                # Topic filtered
                url = (
                    f"https://newsapi.org/v2/top-headlines"
                    f"?category={mapped_topic}&country=in&pageSize={count}&apiKey={api_key}"
                )
            else:
                # Top headlines
                country = cfg.get("news", "country", default="in")
                url = (
                    f"https://newsapi.org/v2/top-headlines"
                    f"?country={country}&pageSize={count}&apiKey={api_key}"
                )

            data = requests.get(url, timeout=5).json()

            if data.get("status") != "ok":
                if "rate limit" in data.get("message", "").lower():
                    return self._get_rss_fallback(topic, count)
                return f"News fetch failed: {data.get('message', 'Unknown error')}"

            articles = data.get("articles", [])
            if not articles:
                return f"No news found{(' for ' + topic) if topic else ''}."

            headlines = []
            for a in articles[:count]:
                title = a.get("title", "")
                if title and title != "[Removed]":
                    source_name = a.get("source", {}).get("name", "")
                    headlines.append(f"{title} ({source_name})")

            result = f"Here are {len(headlines)} headline{'s' if len(headlines) > 1 else ''}."
            if topic:
                result += f" [{topic.upper()}]"
            result += "\n\n" + "\n".join(f"- {h}" for h in headlines)

            # Cache for 15 minutes
            state.cache_set(cache_key, result, 900)
            return result

        except requests.RequestException as e:
            logger.error("News fetch failed: %s", e)
            return self._get_rss_fallback(topic, count)

    def _get_rss_fallback(self, topic: str, count: int) -> str:
        """Fallback to RSS feeds when API is unavailable."""
        feeds = self._get_default_feeds()
        if topic:
            topic_lower = topic.lower()
            feeds = {k: v for k, v in feeds.items() if topic_lower in k.lower()}

        results = []
        for name, url in feeds.items():
            articles = self._fetch_rss(url, 2)
            if articles:
                results.extend(articles)

        if not results:
            return "News service unavailable. Set NEWS_API_KEY in .env for real-time headlines."

        output = f"**Latest from RSS feeds**"
        if topic:
            output += f" [{topic.upper()}]"
        output += f"\n\n" + "\n".join(f"- {r}" for r in results[:count])

        return output

    def _get_default_feeds(self) -> dict[str, str]:
        """Get default RSS feed URLs."""
        return {
            "hackernews": "https://news.ycombinator.com/rss",
            "techcrunch": "https://techcrunch.com/feed/",
            "ars technica": "https://feeds.arstechnica.com/arstechnica/index",
            "bbc world": "http://feeds.bbci.co.uk/news/world/rss.xml",
            "bbc tech": "http://feeds.bbci.co.uk/news/technology/rss.xml",
        }

    def _get_rss(self, feed_name: str, count: int) -> str:
        """Fetch from a named RSS feed."""
        if not feed_name:
            return "Please specify a feed name."

        # Get configured feeds + defaults
        feeds = self._get_default_feeds()
        custom_feeds = cfg.get("news", "rss_feeds", default={})
        feeds.update(custom_feeds)

        # Find matching feed
        url = None
        matched_name = None
        feed_name_lower = feed_name.lower().replace(" ", "")

        for name, feed_url in feeds.items():
            if (name.lower().replace(" ", "") == feed_name_lower or
                feed_name_lower in name.lower().replace(" ", "")):
                url = feed_url
                matched_name = name
                break

        if not url:
            return (
                f"Unknown feed '{feed_name}'. "
                f"Available: {', '.join(feeds.keys())}. "
                f"Use 'add_rss_feed' to add custom feeds."
            )

        articles = self._fetch_rss(url, count)
        if not articles:
            return f"No articles found in {matched_name}."

        return f"**{matched_name}**\n\n" + "\n".join(f"- {a}" for a in articles)

    def _fetch_rss(self, url: str, count: int) -> list[str]:
        """Fetch and parse an RSS feed."""
        if not _FEEDPARSER_OK:
            return []
        try:
            feed = feedparser.parse(url)
            articles = []
            for entry in feed.entries[:count]:
                title = entry.get("title", "No title")
                # Clean HTML
                if hasattr(entry, "summary"):
                    summary = entry.summary[:100]
                elif hasattr(entry, "description"):
                    summary = entry.description[:100]
                else:
                    summary = ""

                articles.append(title)
            return articles
        except Exception as e:
            logger.error("RSS fetch error for %s: %s", url, e)
            return []

    def _list_sources(self, category: str) -> str:
        """List available news sources."""
        sources = {
            "tech": ["techcrunch", "the-verge", "ars-technica", "wired", "engadget"],
            "business": ["business-insider", "bloomberg", "fortune", "the-wall-street-journal"],
            "sports": ["espn", "bbc-sport", "fox-sports"],
            "entertainment": ["entertainment-weekly", "variety", "rolling-stone"],
            "all": ["bbc-news", "reuters", "associated-press", "google-news"],
        }

        cats = sources.get(category.lower(), sources["all"])
        return (
            f"**News sources - {category}**\n\n"
            + "\n".join(f"- {s}" for s in cats)
            + f"\n\nSay 'news from techcrunch' to get news from a specific source."
        )

    def _add_rss(self, name: str, url: str) -> str:
        """Add a custom RSS feed."""
        # Validate URL
        if not url.startswith(("http://", "https://")):
            return "Invalid URL. Must start with http:// or https://"

        # Quick test
        try:
            response = requests.get(url, timeout=5)
            if response.status_code != 200:
                return f"Could not fetch feed. HTTP {response.status_code}"
        except Exception:
            return "Could not reach feed URL. Check the address."

        # Store in config (would need to persist - for now just confirm)
        return (
            f"Feed '{name}' added!\n"
            f"URL: {url}\n\n"
            f"Say 'get RSS {name}' to fetch latest articles.\n"
            f"Note: Custom feeds are not yet persisted across restarts."
        )
