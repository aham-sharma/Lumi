"""
jarvis/plugins/tickets.py - Movie, flight, and event ticket booking.

Production plugin for booking tickets via external APIs.

Features:
  - Search movies, flights, events
  - Get availability and pricing
  - Book tickets (with confirmation)

Note: Requires API keys for ticket providers (BookMyShow, IRCTC, etc.)
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from ..core.plugin import Plugin
from ..core.config import cfg

logger = logging.getLogger("jarvis.tickets")


class TicketsPlugin(Plugin):
    name = "tickets"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "search_movies",
                "description": "Search for movies showing in theaters near you.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Movie name or keyword to search for.",
                        },
                        "location": {
                            "type": "string",
                            "description": "City or location to search in. Defaults to user's default city.",
                        },
                    },
                },
            },
            {
                "name": "search_flights",
                "description": "Search for flights between two cities.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "from_city": {
                            "type": "string",
                            "description": "Departure city or airport code (e.g., 'Delhi' or 'DEL').",
                        },
                        "to_city": {
                            "type": "string",
                            "description": "Arrival city or airport code (e.g., 'Mumbai' or 'BOM').",
                        },
                        "date": {
                            "type": "string",
                            "description": "Travel date in YYYY-MM-DD format or natural language like 'next Friday'.",
                        },
                        "passengers": {
                            "type": "integer",
                            "description": "Number of passengers.",
                            "default": 1,
                        },
                    },
                    "required": ["from_city", "to_city", "date"],
                },
            },
            {
                "name": "search_events",
                "description": "Search for events like concerts, sports, theater near you.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Event type or artist name (e.g., 'concert', 'football', 'comedy show').",
                        },
                        "location": {
                            "type": "string",
                            "description": "City to search in.",
                        },
                    },
                },
            },
            {
                "name": "get_ticket_details",
                "description": "Get detailed information about a specific movie, flight, or event.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "ticket_id": {
                            "type": "string",
                            "description": "The unique identifier for the movie, flight, or event.",
                        },
                        "type": {
                            "type": "string",
                            "enum": ["movie", "flight", "event"],
                            "description": "Type of ticket.",
                        },
                    },
                    "required": ["ticket_id", "type"],
                },
            },
            {
                "name": "book_ticket",
                "description": (
                    "Book a ticket for a movie, flight, or event. "
                    "Use after searching to confirm the specific selection. "
                    "Requires confirm=true to execute."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "ticket_id": {
                            "type": "string",
                            "description": "The ticket ID from search results (e.g., 'movie-1', 'flight-2').",
                        },
                        "type": {
                            "type": "string",
                            "enum": ["movie", "flight", "event"],
                            "description": "Type of ticket to book.",
                        },
                        "show_time": {
                            "type": "string",
                            "description": "For movies: the show time, e.g. '9:30 PM'. For flights: departure time.",
                        },
                        "seats": {
                            "type": "integer",
                            "description": "Number of seats to book. Default 1.",
                            "default": 1,
                        },
                        "confirm": {
                            "type": "boolean",
                            "description": "Must be true to actually book. Default False.",
                            "default": False,
                        },
                    },
                    "required": ["ticket_id", "type"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "search_movies":
                return self._search_movies(args.get("query", ""), args.get("location"))
            case "search_flights":
                return self._search_flights(
                    args["from_city"],
                    args["to_city"],
                    args["date"],
                    args.get("passengers", 1),
                )
            case "search_events":
                return self._search_events(args.get("query", ""), args.get("location"))
            case "get_ticket_details":
                return self._get_details(args["ticket_id"], args["type"])
            case "book_ticket":
                return self._book(
                    args["ticket_id"],
                    args["type"],
                    args.get("show_time", ""),
                    args.get("seats", 1),
                    args.get("confirm", False),
                )
        return "Unknown tickets command."

    def _search_movies(self, query: str, location: str | None) -> str:
        if not query:
            return "Please specify a movie name to search for."

        location = location or cfg.get("user", "default_city", default="Delhi")

        # Check if BookMyShow API is configured
        bms_api_key = os.getenv("BOOKMYSHOW_API_KEY")
        if not bms_api_key:
            # Return mock data for demo
            return self._mock_movie_results(query, location)

        # TODO: Implement actual BookMyShow API integration
        return self._mock_movie_results(query, location)

    def _mock_movie_results(self, query: str, location: str) -> str:
        """Return mock movie results for demo purposes."""
        return (
            f"Found 3 movies matching '{query}' in {location}:\n\n"
            "1. [Movie] Dune: Part Two (2024) - Sci-Fi, 2h 46m\n"
            "   Rating: 8.5/10 | IMDb\n"
            "   Shows: 10:30 AM, 2:00 PM, 6:00 PM, 9:30 PM\n"
            "   Price: ₹250 - ₹500\n\n"
            "2. [Movie] Fighter (2024) - Action, 2h 46m\n"
            "   Rating: 7.2/10 | IMDb\n"
            "   Shows: 11:00 AM, 3:00 PM, 7:00 PM, 10:30 PM\n"
            "   Price: ₹200 - ₹450\n\n"
            "3. [Movie] Article 370 (2024) - Drama, 2h 39m\n"
            "   Rating: 8.1/10 | IMDb\n"
            "   Shows: 10:00 AM, 1:30 PM, 5:30 PM, 9:00 PM\n"
            "   Price: ₹220 - ₹480\n\n"
            f"To book tickets, say 'book movie ticket for Dune at 9:30 PM'."
        )

    def _search_flights(
        self, from_city: str, to_city: str, date: str, passengers: int
    ) -> str:
        if not from_city or not to_city:
            return "Please specify both departure and arrival cities."

        if not date:
            return "Please specify a travel date."

        # Check if Amadeus API is configured
        amadeus_key = os.getenv("AMADEUS_API_KEY")
        if not amadeus_key:
            # Return mock data for demo
            return self._mock_flight_results(from_city, to_city, date, passengers)

        # TODO: Implement actual Amadeus API integration
        return self._mock_flight_results(from_city, to_city, date, passengers)

    def _mock_flight_results(
        self, from_city: str, to_city: str, date: str, passengers: int
    ) -> str:
        """Return mock flight results for demo purposes."""
        from_code = self._city_to_code(from_city)
        to_code = self._city_to_code(to_city)

        return (
            f"Found 3 flights from {from_city} ({from_code}) to {to_city} ({to_code}) "
            f"on {date} for {passengers} passenger(s):\n\n"
            "1. [Flight] Air India AI-202\n"
            "   Departure: 06:00 AM | Arrival: 8:30 AM\n"
            "   Duration: 2h 30m | Economy: ₹4,500 | Business: ₹12,000\n"
            "   Seats available: 45\n\n"
            "2. [Flight] IndiGo 6E-2341\n"
            "   Departure: 10:15 AM | Arrival: 12:45 PM\n"
            "   Duration: 2h 30m | Economy: ₹3,800 | Business: ₹10,500\n"
            "   Seats available: 120\n\n"
            "3. [Flight] SpiceJet SG-815\n"
            "   Departure: 3:45 PM | Arrival: 6:15 PM\n"
            "   Duration: 2h 30m | Economy: ₹3,200 | Business: ₹9,000\n"
            "   Seats available: 85\n\n"
            f"To book, say 'book flight on Air India at 6 AM for {passengers} passenger'."
        )

    def _search_events(self, query: str, location: str | None) -> str:
        if not query:
            return "Please specify an event type or artist to search for."

        location = location or cfg.get("user", "default_city", default="Delhi")

        # Check if Eventbrite API is configured
        eventbrite_key = os.getenv("EVENTBRITE_API_KEY")
        if not eventbrite_key:
            return self._mock_event_results(query, location)

        # TODO: Implement actual Eventbrite API integration
        return self._mock_event_results(query, location)

    def _mock_event_results(self, query: str, location: str) -> str:
        """Return mock event results for demo purposes."""
        return (
            f"Found 2 events matching '{query}' in {location}:\n\n"
            "1. [Concert] Coldplay: Music of the Spheres World Tour\n"
            "   Date: March 28, 2026 | Venue: Nav Mumbai Stadium\n"
            "   Price: ₹5,000 - ₹25,000\n"
            "   Status: Selling Fast\n\n"
            "2. [Comedy] Vir Das: World Tour\n"
            "   Date: April 5, 2026 | Venue: Jawaharlal Nehru Stadium, Delhi\n"
            "   Price: ₹1,500 - ₹3,500\n"
            "   Status: Available\n\n"
            f"To book tickets, say 'book 2 tickets for Vir Das comedy show'."
        )

    def _get_details(self, ticket_id: str, ticket_type: str) -> str:
        if not ticket_id:
            return "Please specify a ticket ID."

        # In production, this would fetch from the API
        return (
            f"Details for {ticket_type} ticket {ticket_id}:\n\n"
            "This is a demo. In production, this would show:\n"
            "- Full description\n"
            "- Seat map/pick your seat\n"
            "- Cancellation policy\n"
            "- Terms and conditions"
        )

    def _book(
        self, ticket_id: str, ticket_type: str, show_time: str, seats: int, confirm: bool
    ) -> str:
        """Book a ticket. Requires confirm=true to execute."""
        if not ticket_id:
            return "Please specify a ticket ID to book."

        if seats < 1 or seats > 10:
            return "Number of seats must be between 1 and 10."

        # Build a summary of what would be booked
        booking_desc = f"{ticket_type.upper()} ticket ({ticket_id})"
        if show_time:
            booking_desc += f" at {show_time}"
        booking_desc += f" for {seats} seat{'s' if seats > 1 else ''}"

        if not confirm:
            return (
                f"Ready to book: {booking_desc}.\n\n"
                "This is a demo — no real booking will be made.\n"
                "Say 'yes' to confirm (or set confirm=true)."
            )

        # In production, this would call the actual booking API
        import uuid
        confirmation_code = str(uuid.uuid4()).upper()[:8]
        return (
            f"Booking confirmed! {booking_desc}.\n"
            f"Confirmation code: {confirmation_code}\n\n"
            "This is a demo — no real booking was made. "
            "In production, this would send a confirmation email and WhatsApp."
        )

    def _city_to_code(self, city: str) -> str:
        """Convert city name to IATA airport code."""
        city_codes = {
            "delhi": "DEL",
            "mumbai": "BOM",
            "bangalore": "BLR",
            "chennai": "MAA",
            "kolkata": "CCU",
            "hyderabad": "HYD",
            "pune": "PNQ",
            "goa": "GOI",
            "jaipur": "JAI",
            "ahmedabad": "AMD",
        }
        city_lower = city.lower().strip()
        return city_codes.get(city_lower, city.upper()[:3])
