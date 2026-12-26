#!/bin/bash
# Telegram kanal agentini ishga tushirish
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
fi
[ -f .env ] || cp .env.example .env
# Telegram akkauntga kirish: web panel -> Panel -> «Telegram akkauntga kirish» (yoki: .venv/bin/python login.py)
exec .venv/bin/python main.py
