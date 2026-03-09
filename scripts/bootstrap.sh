#!/usr/bin/env bash
# First-boot bootstrap script for Jarvis
set -e

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from example. Please edit as needed."
fi

sudo apt-get update
sudo apt-get install -y python3-venv ffmpeg curl git

if ! command -v ollama >/dev/null 2>&1; then
  curl -fsSL https://ollama.com/install.sh | sh
fi

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

ollama pull llama3 || true

exec uvicorn server.main:app --host 0.0.0.0 --port 8000


