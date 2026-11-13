#!/usr/bin/env bash
# GBR Review Scraper Service Runner
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

VENV_PATH="$DIR/venv"

if [ ! -d "$VENV_PATH" ]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_PATH"
    "$VENV_PATH/bin/pip" install --upgrade pip
    "$VENV_PATH/bin/pip" install -r requirements.txt
    "$VENV_PATH/bin/playwright" install chromium
fi

echo "Starting GBR Scraper FastAPI service on port 8780..."
nohup "$VENV_PATH/bin/python3" -m uvicorn server:app --host 127.0.0.1 --port 8780 --workers 1 > "$DIR/service.log" 2>&1 &
echo "Service started in background (PID: $!). Log: $DIR/service.log"
