"""
Unit tests for jarvis.plugins.memory module.
"""
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

# Set test env before importing
os.environ["JARVIS_ENV"] = "test"

from jarvis.plugins.memory import MemoryPlugin


@pytest.fixture
def temp_db(tmp_path):
    """Create a temporary database for testing."""
    db_path = tmp_path / "test_memory.db"
    yield str(db_path)


@pytest.fixture
def memory_plugin(temp_db, monkeypatch):
    """Create a MemoryPlugin with temporary database."""
    # Mock the DB path
    from jarvis.plugins import memory
    monkeypatch.setattr(memory, "_DB_PATH", temp_db)

    plugin = MemoryPlugin()
    yield plugin


class TestMemoryPluginBasics:
    """Basic functionality tests."""

    def test_initialization(self, memory_plugin):
        assert memory_plugin.name == "memory"
        assert memory_plugin._conn is not None

    def test_tools_returns_list(self, memory_plugin):
        tools = memory_plugin.tools()
        assert isinstance(tools, list)
        assert len(tools) > 0

    def test_all_tools_have_required_fields(self, memory_plugin):
        for tool in memory_plugin.tools():
            assert "name" in tool
            assert "description" in tool
            assert "input_schema" in tool


class TestRememberFact:
    """Tests for remember_fact functionality."""

    def test_remember_fact(self, memory_plugin):
        result = memory_plugin._remember("test_key", "test_value")
        assert "remembered" in result.lower() or "got it" in result.lower()

    def test_remember_fact_case_normalized(self, memory_plugin):
        memory_plugin._remember("MyKey", "my value")
        result = memory_plugin._recall("mykey")
        assert "mykey" in result.lower()
        assert "my value" in result.lower()

    def test_recall_fact(self, memory_plugin):
        memory_plugin._remember("project", " Jarvis 2.0")
        result = memory_plugin._recall("project")
        assert "project" in result.lower()
        assert "Jarvis" in result

    def test_recall_empty_query(self, memory_plugin):
        result = memory_plugin._recall("")
        assert isinstance(result, str)


class TestForgetFact:
    """Tests for forget_fact functionality."""

    def test_forget_existing_fact(self, memory_plugin):
        memory_plugin._remember("temp_key", "temp_value")
        result = memory_plugin._forget("temp_key")
        assert "forgotten" in result.lower() or "deleted" in result.lower()

    def test_forget_nonexistent_fact(self, memory_plugin):
        result = memory_plugin._forget("nonexistent_key_xyz")
        assert isinstance(result, str)


class TestContacts:
    """Tests for contact management."""

    def test_add_valid_contact(self, memory_plugin):
        result = memory_plugin._add_contact("mom", "+14155238886", "family")
        assert "saved" in result.lower() or "contact" in result.lower()

    def test_add_invalid_phone(self, memory_plugin):
        result = memory_plugin._add_contact("dad", "invalid_phone", "")
        assert "invalid" in result.lower() or "format" in result.lower()

    def test_get_contact(self, memory_plugin):
        memory_plugin._add_contact("wife", "+14155238886", "family")
        phone, label = memory_plugin._get_contact("wife")
        assert phone == "+14155238886"
        assert label == "family"

    def test_get_contact_case_insensitive(self, memory_plugin):
        memory_plugin._add_contact("boss", "+14155238886", "work")
        phone, label = memory_plugin._get_contact("Boss")
        assert phone == "+14155238886"

    def test_get_nonexistent_contact(self, memory_plugin):
        phone, label = memory_plugin._get_contact("nonexistent_person_xyz")
        assert phone is None
        assert label is None

    def test_list_contacts_empty(self, memory_plugin):
        result = memory_plugin._list_contacts()
        assert "no contacts" in result.lower()

    def test_list_contacts(self, memory_plugin):
        memory_plugin._add_contact("alice", "+14155238886", "friend")
        memory_plugin._add_contact("bob", "+14155238887", "work")
        result = memory_plugin._list_contacts()
        assert "alice" in result.lower()
        assert "bob" in result.lower()

    def test_delete_contact(self, memory_plugin):
        memory_plugin._add_contact("temp_contact", "+14155238886", "temp")
        result = memory_plugin._delete_contact("temp_contact")
        assert "deleted" in result.lower() or "removed" in result.lower()

    def test_delete_nonexistent_contact(self, memory_plugin):
        result = memory_plugin._delete_contact("nonexistent_contact_xyz")
        assert "no contact" in result.lower() or "not found" in result.lower()


class TestContextForPrompt:
    """Tests for get_context_for_prompt."""

    def test_empty_context(self, memory_plugin):
        result = memory_plugin.get_context_for_prompt()
        assert result == ""

    def test_context_with_facts(self, memory_plugin):
        memory_plugin._remember("name", "Alice")
        memory_plugin._remember("city", "New York")
        result = memory_plugin.get_context_for_prompt()
        assert "name" in result.lower()
        assert "city" in result.lower()
        assert "Alice" in result


class TestStructuredSnapshot:
    def test_export_snapshot(self, memory_plugin):
        memory_plugin._remember("name", "Alice")
        memory_plugin._learn_pref("preferences", "theme", "dark")
        memory_plugin._add_contact("bob", "+14155238886", "friend")

        snapshot = memory_plugin.export_snapshot()
        assert snapshot["current_user"]
        assert any(item["key"] == "name" for item in snapshot["facts"])
        assert "preferences" in snapshot["preferences"]
        assert any(item["name"] == "bob" for item in snapshot["contacts"])

    def test_search_snapshot_filters_results(self, memory_plugin):
        memory_plugin._remember("project", "Jarvis")
        memory_plugin._remember("city", "Delhi")

        snapshot = memory_plugin.search_snapshot("jarvis")
        assert len(snapshot["facts"]) == 1
        assert snapshot["facts"][0]["key"] == "project"
