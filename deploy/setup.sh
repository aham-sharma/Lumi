#!/usr/bin/env bash
# ============================================================================
# Jarvis AI Assistant — Raspberry Pi 4 Setup Script
# ============================================================================
# Run: chmod +x setup.sh && sudo ./setup.sh
#
# This script:
#   1. Installs system packages (ALSA, PortAudio, SPI tools, etc.)
#   2. Creates a Python virtual environment
#   3. Installs Python dependencies
#   4. Configures ALSA for USB sound adapter
#   5. Enables SPI for WS2812B LED ring
#   6. Installs the systemd service for auto-start
#   7. Creates the .jarvis data directory
# ============================================================================

set -euo pipefail

JARVIS_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$JARVIS_DIR/.venv"
JARVIS_USER="${SUDO_USER:-pi}"
JARVIS_HOME=$(eval echo "~$JARVIS_USER")

echo "============================================"
echo "  Jarvis AI Assistant — Pi 4 Setup"
echo "============================================"
echo "Install dir: $JARVIS_DIR"
echo "User:        $JARVIS_USER"
echo ""

# ── 1. System packages ──────────────────────────────────────────────────────
echo "[1/7] Installing system packages..."
apt-get update -qq
apt-get install -y -qq \
    python3-dev python3-pip python3-venv \
    portaudio19-dev libportaudio2 \
    libasound2-dev alsa-utils \
    libatlas-base-dev libopenblas-dev \
    libffi-dev libssl-dev \
    ffmpeg \
    espeak-ng \
    spi-tools \
    wmctrl xdotool \
    tesseract-ocr \
    curl wget git \
    2>/dev/null

echo "  System packages installed."

# ── 2. Python virtual environment ────────────────────────────────────────────
echo "[2/7] Setting up Python virtual environment..."
if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
    echo "  Created venv at $VENV_DIR"
else
    echo "  Venv already exists at $VENV_DIR"
fi

source "$VENV_DIR/bin/activate"
pip install --upgrade pip setuptools wheel -q

# ── 3. Python dependencies ──────────────────────────────────────────────────
echo "[3/7] Installing Python dependencies..."
pip install -r "$JARVIS_DIR/jarvis/requirements.txt" -q 2>/dev/null || true

# ARM64-specific: install rpi-ws281x for LED ring
if [ "$(uname -m)" = "aarch64" ] || [ "$(uname -m)" = "armv7l" ]; then
    echo "  Installing Pi-specific packages..."
    pip install rpi-ws281x adafruit-circuitpython-neopixel -q 2>/dev/null || true
fi

echo "  Python dependencies installed."

# ── 4. ALSA configuration ──────────────────────────────────────────────────
echo "[4/7] Configuring ALSA for USB sound adapter..."
ASOUNDRC="$JARVIS_HOME/.asoundrc"
if [ ! -f "$ASOUNDRC" ]; then
    cp "$JARVIS_DIR/deploy/asoundrc" "$ASOUNDRC"
    chown "$JARVIS_USER:$JARVIS_USER" "$ASOUNDRC"
    echo "  Copied ALSA config to $ASOUNDRC"
    echo "  NOTE: Edit $ASOUNDRC and set the correct card number."
    echo "        Run 'arecord -l' and 'aplay -l' to find your USB device."
else
    echo "  ALSA config already exists at $ASOUNDRC — skipping."
fi

# ── 5. Enable SPI ───────────────────────────────────────────────────────────
echo "[5/7] Enabling SPI for LED ring..."
if [ -f /boot/config.txt ]; then
    BOOT_CONFIG="/boot/config.txt"
elif [ -f /boot/firmware/config.txt ]; then
    BOOT_CONFIG="/boot/firmware/config.txt"
else
    BOOT_CONFIG=""
fi

if [ -n "$BOOT_CONFIG" ]; then
    if ! grep -q "dtparam=spi=on" "$BOOT_CONFIG"; then
        echo "" >> "$BOOT_CONFIG"
        echo "# Jarvis: Enable SPI for WS2812B LED ring" >> "$BOOT_CONFIG"
        echo "dtparam=spi=on" >> "$BOOT_CONFIG"
        echo "  SPI enabled in $BOOT_CONFIG"
    else
        echo "  SPI already enabled."
    fi

    if grep -q "dtparam=audio=on" "$BOOT_CONFIG"; then
        sed -i 's/dtparam=audio=on/dtparam=audio=off/' "$BOOT_CONFIG"
        echo "  Disabled built-in audio (using USB adapter)."
    fi
else
    echo "  WARNING: Could not find boot config file."
fi

# ── 6. Systemd service ──────────────────────────────────────────────────────
echo "[6/7] Installing systemd service..."
SERVICE_FILE="/etc/systemd/system/jarvis.service"

# Update paths in service file
sed -e "s|/home/pi/jarvis_module_main-gemini|$JARVIS_DIR|g" \
    -e "s|User=pi|User=$JARVIS_USER|g" \
    -e "s|Group=pi|Group=$JARVIS_USER|g" \
    -e "s|ReadWritePaths=/home/pi/.jarvis|ReadWritePaths=$JARVIS_HOME/.jarvis|g" \
    "$JARVIS_DIR/deploy/jarvis.service" > "$SERVICE_FILE"

systemctl daemon-reload
systemctl enable jarvis.service
echo "  Service installed and enabled."
echo "  Start with: sudo systemctl start jarvis"
echo "  Logs with:  sudo journalctl -u jarvis -f"

# ── 7. Data directory ──────────────────────────────────────────────────────
echo "[7/7] Creating data directory..."
mkdir -p "$JARVIS_HOME/.jarvis"
chown -R "$JARVIS_USER:$JARVIS_USER" "$JARVIS_HOME/.jarvis"

# .env file
if [ ! -f "$JARVIS_DIR/.env" ]; then
    if [ -f "$JARVIS_DIR/.env.example" ]; then
        cp "$JARVIS_DIR/.env.example" "$JARVIS_DIR/.env"
        chown "$JARVIS_USER:$JARVIS_USER" "$JARVIS_DIR/.env"
        echo "  Created .env from .env.example — EDIT IT with your API keys!"
    fi
fi

echo ""
echo "============================================"
echo "  Setup complete!"
echo "============================================"
echo ""
echo "Next steps:"
echo "  1. Edit .env with your API keys:  nano $JARVIS_DIR/.env"
echo "  2. Edit ALSA config if needed:    nano $JARVIS_HOME/.asoundrc"
echo "  3. Reboot to apply SPI/audio:     sudo reboot"
echo "  4. After reboot, start Jarvis:    sudo systemctl start jarvis"
echo "  5. Check logs:                    sudo journalctl -u jarvis -f"
echo ""
