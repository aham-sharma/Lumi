"""
jarvis/plugins/expense.py - Expense tracking with SQLite.

Features:
  - Log expenses via voice ("I spent $50 on groceries")
  - Monthly spending summaries
  - Category-based tracking
  - Budget alerts
  - Search expenses

Setup:
  Set EXPENSE_DB_PATH in .env for custom location.
  Default: ~/.jarvis_expenses.db
"""
from __future__ import annotations

import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.expense")

_EXPENSE_DB = Path.home() / ".jarvis_expenses.db"


class ExpensePlugin(Plugin):
    name = "expense"

    def __init__(self):
        self._init_db()

    def _init_db(self):
        """Initialize the expense database."""
        try:
            self._conn = sqlite3.connect(str(_EXPENSE_DB), check_same_thread=False)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    amount REAL NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT,
                    date TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS budgets (
                    category TEXT PRIMARY KEY,
                    monthly_limit REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            self._conn.commit()
            logger.info("Expense DB ready at %s", _EXPENSE_DB)
        except sqlite3.Error as e:
            logger.error("Failed to open expense DB: %s", e)
            self._conn = None

    def tools(self) -> list[dict]:
        return [
            {
                "name": "log_expense",
                "description": (
                    "Log a new expense or purchase. "
                    "Use when user says 'I spent', 'I bought', 'expense', 'purchase'. "
                    "Example: 'I spent 50 rupees on groceries' or 'paid 20 dollars for lunch'"
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "amount": {
                            "type": "number",
                            "description": "Amount spent (number only, no currency symbol)",
                        },
                        "category": {
                            "type": "string",
                            "description": "Category: food, transport, shopping, entertainment, bills, health, other",
                        },
                        "description": {
                            "type": "string",
                            "description": "Optional description or item name",
                        },
                    },
                    "required": ["amount", "category"],
                },
            },
            {
                "name": "monthly_summary",
                "description": "Get a summary of spending for this month or a specific month.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "month": {
                            "type": "string",
                            "description": "Month in YYYY-MM format, or 'this' for current month",
                            "default": "this",
                        },
                    },
                },
            },
            {
                "name": "category_spending",
                "description": "Get spending breakdown by category for a time period.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "period": {
                            "type": "string",
                            "description": "Time period: week, month, or year",
                            "default": "month",
                        },
                    },
                },
            },
            {
                "name": "search_expenses",
                "description": "Search through expense history by keyword.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Keyword to search in descriptions",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum results",
                            "default": 10,
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "set_budget",
                "description": "Set a monthly budget for a category.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "description": "Category to budget for",
                        },
                        "amount": {
                            "type": "number",
                            "description": "Monthly budget limit",
                        },
                    },
                    "required": ["category", "amount"],
                },
            },
            {
                "name": "check_budget",
                "description": "Check how much of the budget is remaining for a category.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "description": "Category to check budget for",
                        },
                    },
                    "required": ["category"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if self._conn is None:
            return "Expense database unavailable."

        match tool_name:
            case "log_expense":
                return self._log(
                    args["amount"],
                    args["category"],
                    args.get("description", ""),
                )
            case "monthly_summary":
                return self._monthly(args.get("month", "this"))
            case "category_spending":
                return self._by_category(args.get("period", "month"))
            case "search_expenses":
                return self._search(args["query"], args.get("limit", 10))
            case "set_budget":
                return self._set_budget(args["category"], args["amount"])
            case "check_budget":
                return self._check_budget(args["category"])
        return "Unknown expense command."

    def _log(self, amount: float, category: str, description: str) -> str:
        if amount <= 0:
            return "Amount must be positive."

        valid_categories = {"food", "transport", "shopping", "entertainment", "bills", "health", "other"}
        category = category.lower().strip()
        if category not in valid_categories:
            return f"Invalid category. Use one of: {', '.join(valid_categories)}"

        now = datetime.now()
        date_str = now.strftime("%Y-%m-%d")
        created = now.isoformat()

        try:
            self._conn.execute(
                "INSERT INTO expenses (amount, category, description, date, created_at) VALUES (?, ?, ?, ?, ?)",
                (amount, category, description, date_str, created),
            )
            self._conn.commit()

            # Check budget
            budget_info = self._check_budget_internal(category)
            msg = f"Logged: ${amount:.2f} on {category}"
            if budget_info:
                msg += f". {budget_info}"
            return msg

        except sqlite3.Error as e:
            logger.error("Failed to log expense: %s", e)
            return f"Could not log expense: {e}"

    def _monthly(self, month: str) -> str:
        import re
        if month == "this":
            month = datetime.now().strftime("%Y-%m")
        elif not re.match(r"(\d{4})-(\d{2})", month):
            return "Use YYYY-MM format for month, e.g. 2026-03 or 'this'"

        try:
            rows = self._conn.execute(
                """
                SELECT amount, category FROM expenses
                WHERE date LIKE ?
                ORDER BY date DESC
                """,
                (f"{month}%",),
            ).fetchall()

            if not rows:
                return f"No expenses found for {month}."

            total = sum(r[0] for r in rows)
            by_cat = {}
            for amount, cat in rows:
                by_cat[cat] = by_cat.get(cat, 0) + amount

            cat_lines = [f"  {cat}: ${amt:.2f}" for cat, amt in sorted(by_cat.items(), key=lambda x: -x[1])]
            return (
                f"**Monthly Summary {month}**\n\n"
                f"Total: ${total:.2f}\n"
                f"Transactions: {len(rows)}\n\n"
                + "\n".join(cat_lines)
            )

        except sqlite3.Error as e:
            return f"Could not get summary: {e}"

    def _by_category(self, period: str) -> str:
        now = datetime.now()
        if period == "week":
            start = (now - __import__("datetime").timedelta(days=7)).strftime("%Y-%m-%d")
        elif period == "year":
            start = now.strftime("%Y-01-01")
        else:  # month
            start = now.strftime("%Y-%m-01")

        try:
            rows = self._conn.execute(
                """
                SELECT category, SUM(amount) as total, COUNT(*) as count
                FROM expenses
                WHERE date >= ?
                GROUP BY category
                ORDER BY total DESC
                """,
                (start,),
            ).fetchall()

            if not rows:
                return f"No expenses found for this {period}."

            total_all = sum(r[1] for r in rows)
            lines = []
            for cat, total, count in rows:
                pct = (total / total_all * 100) if total_all else 0
                bar = "█" * int(pct / 5)
                lines.append(f"{cat:15} ${total:8.2f} ({count:2} items) {bar} {pct:.0f}%")

            return (
                f"**Spending by Category ({period})**\n\n"
                + "\n".join(lines)
                + f"\n\nTotal: ${total_all:.2f}"
            )

        except sqlite3.Error as e:
            return f"Could not get category breakdown: {e}"

    def _search(self, query: str, limit: int) -> str:
        try:
            rows = self._conn.execute(
                """
                SELECT date, amount, category, description
                FROM expenses
                WHERE description LIKE ? OR category LIKE ?
                ORDER BY date DESC
                LIMIT ?
                """,
                (f"%{query}%", f"%{query}%", limit),
            ).fetchall()

            if not rows:
                return f"No expenses found matching '{query}'."

            lines = [f"[{date}] ${amt:.2f} - {cat}: {desc or '(no description)'}" for date, amt, cat, desc in rows]
            return f"Found {len(rows)} expense(s):\n\n" + "\n".join(lines)

        except sqlite3.Error as e:
            return f"Search failed: {e}"

    def _set_budget(self, category: str, amount: float) -> str:
        if amount <= 0:
            return "Budget must be positive."

        category = category.lower()
        now = datetime.now().isoformat()

        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO budgets (category, monthly_limit, created_at) VALUES (?, ?, ?)",
                (category, amount, now),
            )
            self._conn.commit()
            return f"Budget set: ${amount:.2f}/month for {category}"

        except sqlite3.Error as e:
            return f"Could not set budget: {e}"

    def _check_budget_internal(self, category: str) -> str | None:
        """Internal method to check budget status."""
        try:
            budget_row = self._conn.execute(
                "SELECT monthly_limit FROM budgets WHERE category = ?",
                (category,),
            ).fetchone()

            if not budget_row:
                return None

            monthly_limit = budget_row[0]
            month_start = datetime.now().strftime("%Y-%m-01")

            spent = self._conn.execute(
                "SELECT SUM(amount) FROM expenses WHERE category = ? AND date >= ?",
                (category, month_start),
            ).fetchone()[0] or 0

            remaining = monthly_limit - spent
            pct = (spent / monthly_limit * 100) if monthly_limit else 0

            if pct >= 100:
                return f"⚠️ Budget exceeded! You've spent ${spent:.2f} of ${monthly_limit:.2f}"
            elif pct >= 80:
                return f"⚠️ {pct:.0f}% of budget used (${spent:.2f} of ${monthly_limit:.2f})"
            else:
                return f"${remaining:.2f} remaining of ${monthly_limit:.2f} budget"

        except sqlite3.Error:
            return None

    def _check_budget(self, category: str) -> str:
        category = category.lower()
        result = self._check_budget_internal(category)
        if not result:
            return f"No budget set for {category}. Say 'set budget for {category} to $X' to set one."
        return f"**Budget for {category}:**\n{result}"
