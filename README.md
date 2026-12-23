# Dellivery NDR Rescue

AI agent that rescues failed cash-on-delivery orders. See CLAUDE.md for the full brief.

## Local setup
```bash
docker compose up -d
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp ../.env.example ../.env
set -a; source ../.env; set +a                      # export env vars for alembic
alembic upgrade head
uvicorn app.main:app --reload --env-file ../.env
pytest
```
