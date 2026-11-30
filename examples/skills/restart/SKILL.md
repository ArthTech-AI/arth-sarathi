---
name: restart
description: "Kill and restart local dev servers. Usage: /restart <service-name>"
user-invocable: true
arguments: "<service-name>"
---

# /restart — Dev Server Management

Kill and restart local development servers.

## Service Configuration

**CUSTOMIZE THIS SECTION for your project.** Define your services, ports, directories, and start commands below.

| Service  | Port | Directory | Venv | Start Command |
|----------|------|-----------|------|---------------|
| Frontend | 3000 | `frontend/` | N/A | `cd frontend && npm run dev` |
| Backend  | 8000 | `backend/` | `.venv` | `cd backend && source .venv/bin/activate && uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload` |

Add or remove services as needed for your project.

## Instructions

### 1. Kill existing processes

Kill processes by port AND orphaned subprocess workers:

```bash
# Step 1a: Kill by port (catches main processes)
lsof -ti:<PORT> | xargs kill -9 2>/dev/null

# Step 1b: Kill orphaned subprocess workers if applicable
# Some frameworks (e.g., multiprocessing, Celery) spawn workers that
# survive parent kill. Add pkill patterns for your framework:
# pkill -9 -f "<your-process-pattern>" 2>/dev/null
```

### 2. Verify ports are free

```bash
# Wait 2 seconds for ports to free up
sleep 2

# Verify ports are clear
lsof -i:<PORT>
# Should return nothing. If still occupied, retry kill.
```

### 3. Start services

Start each server in background using the exact commands from the configuration table:

```bash
cd <directory> && <start-command> &
```

**Notes:**
- Source virtual environments before starting Python services
- Source `.env` or `.env.local` if environment variables are required
- Run each service in the background

### 4. Health check

Verify services are actually serving:

```bash
# Backend health check
curl -s http://localhost:<BACKEND_PORT>/health

# Frontend health check
curl -s http://localhost:<FRONTEND_PORT> -o /dev/null -w "%{http_code}"
```

### 5. Report status

Report which services are running:

```
Service Status:
  frontend  — running on :3000
  backend   — running on :8000
```

## Argument Patterns

| User Input | Action |
|-----------|--------|
| `/restart` (no args) | Kill and restart ALL services |
| `/restart backend` | Kill and restart only backend |
| `/restart frontend` | Kill and restart only frontend |
| `/restart <service>` | Kill and restart only that service |

## Rules

- Always kill existing processes BEFORE starting new ones
- Verify ports are free before starting
- Run health checks to confirm services are actually serving
- If a service fails to start, report the error — don't silently continue
- Use `lsof` to find processes on ports, not `ps | grep` (more reliable)
