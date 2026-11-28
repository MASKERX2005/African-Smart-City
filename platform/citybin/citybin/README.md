# CityBin Copilot

Control center for a fleet of smart bins (companion to the SmartBin Pro bin). It listens to every
bin, raises alerts when a compartment is full, tells the waste company that serves the zone,
sends a truck, and keeps a tamper-evident record. A copilot answers questions and proposes pickup
plans that a person approves. **Hackathon prototype: sample data, simulated email/SMS.**

## Run it (2 minutes)
```
pip install -r requirements.txt
python manage.py seed-demo                      # 14 fake bins, 3 accounts, device keys
python -m flask --app "citybin:create_app" run -p 8000      # or: make run
python tools/fleet_simulator.py --keys data/demo_devices.json --speed 20   # second terminal
```
Open http://127.0.0.1:8000 . Accounts (password `citybin-demo`): `admin`, `operator`, `collector`.
Add `--attack` to the simulator to watch forged messages get refused (Devices page, admin).
Add `--silent B-012` to simulate a dead bin.

With Docker and HTTPS: `cp .env.example .env`, fill the two keys, `docker compose up -d --build`, open https://localhost.

## Pages
Command center (map, queue, copilot suggestion) · Bins · Bin detail (4 compartments, 24 h, forecast) ·
Dispatch (Detected / Company notified / On the way / Emptied) · Copilot · Devices and audit (admin) ·
Collector (phone view).

## DevOps
Dockerfile (non-root, healthcheck) · docker-compose + Caddy HTTPS · GitHub Actions
(ruff, pytest, bandit, pip-audit, docker build, trivy, smoke test, weekly schedule) · `/healthz`
`/readyz` `/metrics` (Prometheus text) · JSON logs · encrypted backup/restore · Makefile · 12-factor config.

## Docs
`docs/SECURITY.md` (threats and limits) · `docs/HARDWARE_LINK.md` (how Uno R3 and ESP32 bins connect).

## Tested vs not tested
Tested: 34 automated tests, ruff, bandit, pip-audit, live run with gunicorn, simulator, browser screenshots.
Not tested: real hardware, the Docker image build and Caddy (no Docker daemon in the build environment),
real email/SMS delivery, more than one worker.
