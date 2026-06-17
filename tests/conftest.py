"""pytest configuration and fixtures for Jarvis tests."""
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add jarvis to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Set test environment variables before any imports
os.environ.setdefault("JARVIS_ENV", "test")
os.environ.setdefault("GEMINI_API_KEY", "test_gemini_key_12345")
os.environ.setdefault("GROQ_API_KEY", "test_groq_key_12345")


@pytest.fixture
def mock_state():
    """Mock the JarvisState singleton."""
    with patch("jarvis.core.state.state") as mock:
        mock.conversation_history = []
        mock.caps = {"groq_stt": True, "edge_tts": True}
        mock.active_timers = {}
        mock._cache = {}
        yield mock


@pytest.fixture
def mock_config():
    """Mock the config singleton."""
    with patch("jarvis.core.config.cfg") as mock:
        mock.get = lambda *keys, **kwargs: kwargs.get("default")
        yield mock


@pytest.fixture
def mock_ai_client():
    """Mock the Gemini AI client."""
    with patch("jarvis.core.ai._client") as mock:
        mock.chats.create.return_value = MagicMock()
        yield mock


@pytest.fixture
def mock_twilio_client():
    """Mock the Twilio client for messaging tests."""
    with patch("jarvis.plugins.messaging._twilio_client") as mock:
        yield mock


@pytest.fixture
def mock_tts():
    """Mock the TTS speak function."""
    with patch("jarvis.core.tts.speak") as mock:
        yield mock


@pytest.fixture
def mock_stt():
    """Mock the STT listen function."""
    with patch("jarvis.core.stt.listen") as mock:
        mock.return_value = ""
        yield mock


@pytest.fixture
def sample_conversation():
    """Sample conversation history for testing."""
    return [
        {"role": "user", "content": "Hello Jarvis"},
        {"role": "assistant", "content": "Hello, sir. How can I assist you today?"},
    ]


@pytest.fixture
def temp_memory_db(tmp_path):
    """Temporary memory database for testing."""
    db_path = tmp_path / ".test_jarvis_memory.db"
    return str(db_path)
