@echo off
cd /d %~dp0
start "" http://127.0.0.1:8770
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8770
