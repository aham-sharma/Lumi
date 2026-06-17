"""
jarvis/core/metrics.py - Prometheus metrics export for Jarvis.

Production features:
  - Request counting by endpoint
  - Latency histograms
  - Error rate tracking
  - Plugin health metrics
  - System resource metrics

Usage:
  - GET /metrics for Prometheus scraping
  - Use with Grafana for visualization
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

# Simple in-memory metrics (for production, use prometheus_client library)
_metrics_lock = threading.Lock()

# Counters: {name: count}
_counters: dict[str, int] = defaultdict(int)

# Gauges: {name: value}
_gauges: dict[str, float] = {}

# Histograms: {name: [values]}
_histograms: dict[str, list[float]] = defaultdict(list)
_HISTOGRAM_MAX_SIZE = 1000

# Labels: {counter_name: {label_key: count}}
_labels: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))


@dataclass
class Counter:
    """Thread-safe counter metric."""
    name: str
    description: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def inc(self, value: int = 1, labels: dict[str, str] | None = None):
        with self._lock:
            _counters[self.name] += value
            if labels:
                label_key = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
                _labels[self.name][label_key] += value

    def value(self) -> int:
        with self._lock:
            return _counters.get(self.name, 0)


@dataclass
class Gauge:
    """Thread-safe gauge metric."""
    name: str
    description: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def set(self, value: float):
        with self._lock:
            _gauges[self.name] = value

    def inc(self, value: float = 1):
        with self._lock:
            _gauges[self.name] = _gauges.get(self.name, 0) + value

    def dec(self, value: float = 1):
        with self._lock:
            _gauges[self.name] = _gauges.get(self.name, 0) - value

    def value(self) -> float:
        with self._lock:
            return _gauges.get(self.name, 0)


@dataclass
class Histogram:
    """Thread-safe histogram metric."""
    name: str
    description: str = ""
    buckets: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def observe(self, value: float, labels: dict[str, str] | None = None):
        with self._lock:
            hist_key = self.name
            if labels:
                hist_key = f"{self.name}:{','.join(f'{k}={v}' for k, v in sorted(labels.items()))}"

            _histograms[hist_key].append(value)
            # Keep only recent values to prevent memory bloat
            if len(_histograms[hist_key]) > _HISTOGRAM_MAX_SIZE:
                _histograms[hist_key] = _histograms[hist_key][-500:]

    def get_percentile(self, percentile: float) -> float:
        with self._lock:
            values = _histograms.get(self.name, [])
            if not values:
                return 0.0
            sorted_values = sorted(values)
            idx = int(len(sorted_values) * percentile / 100)
            return sorted_values[min(idx, len(sorted_values) - 1)]

    def get_bucket_counts(self) -> dict[float, int]:
        """Get histogram bucket counts."""
        with self._lock:
            values = _histograms.get(self.name, [])
            if not values:
                return {b: 0 for b in self.buckets}

            result = {}
            for bucket in self.buckets:
                result[bucket] = sum(1 for v in values if v <= bucket)
            return result


# Pre-defined metrics
COMMANDS_TOTAL = Counter("jarvis_commands_total", "Total commands processed")
COMMANDS_SUCCESS = Counter("jarvis_commands_success", "Successful commands")
COMMANDS_FAILED = Counter("jarvis_commands_failed", "Failed commands")

API_REQUESTS = Counter("jarvis_api_requests_total", "Total API requests")
API_LATENCY = Histogram("jarvis_api_latency_seconds", "API request latency")

PLUGIN_INVOCATIONS = Counter("jarvis_plugin_invocations_total", "Plugin invocations by name")
PLUGIN_ERRORS = Counter("jarvis_plugin_errors_total", "Plugin errors by name")
PLUGIN_LATENCY = Histogram("jarvis_plugin_latency_seconds", "Plugin execution latency")

WHATSAPP_SENT = Counter("jarvis_whatsapp_messages_sent", "WhatsApp messages sent")
WHATSAPP_FAILED = Counter("jarvis_whatsapp_messages_failed", "WhatsApp message failures")
TELEGRAM_SENT = Counter("jarvis_telegram_messages_sent", "Telegram messages sent")
EMAIL_SENT = Counter("jarvis_email_sent", "Emails sent")

STT_REQUESTS = Counter("jarvis_stt_requests_total", "STT requests")
STT_LATENCY = Histogram("jarvis_stt_latency_seconds", "STT transcription latency")
STT_ERRORS = Counter("jarvis_stt_errors_total", "STT errors")

TTS_REQUESTS = Counter("jarvis_tts_requests_total", "TTS requests")
TTS_LATENCY = Histogram("jarvis_tts_latency_seconds", "TTS latency")

ACTIVE_TIMERS = Gauge("jarvis_active_timers", "Number of active timers")
MEMORY_USAGE_MB = Gauge("jarvis_memory_usage_mb", "Memory usage in MB")
CONVERSATION_HISTORY_LENGTH = Gauge("jarvis_conversation_history_length", "Conversation history length")


class Timer:
    """Context manager for timing operations."""

    def __init__(self, histogram: Histogram, labels: dict[str, str] | None = None):
        self.histogram = histogram
        self.labels = labels
        self.start_time: float = 0

    def __enter__(self):
        self.start_time = time.perf_counter()
        return self

    def __exit__(self, *args):
        elapsed = time.perf_counter() - self.start_time
        self.histogram.observe(elapsed, self.labels)


def get_metrics() -> dict:
    """Get all metrics in Prometheus format."""
    with _metrics_lock:
        return {
            "counters": dict(_counters),
            "gauges": dict(_gauges),
            "labels": dict(_labels),
            "histograms": {
                name: {
                    "count": len(values),
                    "sum": sum(values),
                    "p50": _percentile(values, 50),
                    "p95": _percentile(values, 95),
                    "p99": _percentile(values, 99),
                }
                for name, values in _histograms.items()
            },
        }


def format_prometheus() -> str:
    """Format metrics in Prometheus exposition format."""
    lines = []

    with _metrics_lock:
        # Counters
        for name, value in _counters.items():
            lines.append(f"# TYPE {name} counter")
            lines.append(f"# HELP {name}")
            lines.append(f"{name} {value}")
            # Labels
            if name in _labels:
                for label_key, label_value in _labels[name].items():
                    lines.append(f"{name}{{{label_key}}} {label_value}")

        # Gauges
        for name, value in _gauges.items():
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"# HELP {name}")
            lines.append(f"{name} {value}")

        # Histograms
        for name, values in _histograms.items():
            if values:
                lines.append(f"# TYPE {name} histogram")
                lines.append(f"# HELP {name}")
                bucket_counts = {}
                buckets = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
                for bucket in buckets:
                    bucket_counts[bucket] = sum(1 for v in values if v <= bucket)
                for bucket, count in bucket_counts.items():
                    lines.append(f'{name}_bucket{{le="{bucket}"}} {count}')
                lines.append(f'{name}_bucket{{le="+Inf"}} {len(values)}')
                lines.append(f"{name}_sum {sum(values)}")
                lines.append(f"{name}_count {len(values)}")

    return "\n".join(lines)


def _percentile(values: list[float], percentile: float) -> float:
    """Calculate percentile of values."""
    if not values:
        return 0.0
    sorted_values = sorted(values)
    idx = int(len(sorted_values) * percentile / 100)
    return sorted_values[min(idx, len(sorted_values) - 1)]


def reset_metrics():
    """Reset all metrics (mainly for testing)."""
    global _counters, _gauges, _histograms, _labels
    with _metrics_lock:
        _counters = defaultdict(int)
        _gauges = {}
        _histograms = defaultdict(list)
        _labels = defaultdict(lambda: defaultdict(int))
