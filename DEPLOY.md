# Deployment Guide

This project is a long-running Python Telegram bot. Deploy it as a `systemd` service on the server. You do not need Nginx unless you later add webhooks or a web UI.

## 1. Prepare locally

Use Python 3.10 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/preflight_check.py --strict-calendar
python scripts/bootstrap_google_token.py
```

Before copying `.env` to the server, set a production database path such as:

```env
DATABASE_PATH=/home/ubuntu/myvina/data/myvina.sqlite3
```

## 2. Copy the project to the server

Recommended:

```bash
rsync -avz --delete \
  --exclude '.git/' \
  --exclude '.venv/' \
  --exclude '__pycache__/' \
  ./ ubuntu@47.129.171.216:~/myvina/
```

Then upload secrets separately:

```bash
scp -i /path/to/minh-2k4.pem .env credentials.json token.json ubuntu@47.129.171.216:~/myvina/
```

If you prefer GitHub, clone the repo on the server and upload only `.env`, `credentials.json`, and `token.json`.

## 3. Install runtime and dependencies on the server

SSH in:

```bash
ssh -i /path/to/minh-2k4.pem ubuntu@47.129.171.216
```

Install Python tooling:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-venv python3-pip
python3 --version
```

`python3` must be 3.10 or newer.

Create the venv and install dependencies:

```bash
cd ~/myvina
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python scripts/preflight_check.py --strict-calendar
```

## 4. Install the service

Copy the included unit file into `systemd`:

```bash
sudo cp ~/myvina/deploy/myvina.service /etc/systemd/system/myvina.service
sudo systemctl daemon-reload
sudo systemctl enable myvina
sudo systemctl start myvina
```

Check the logs:

```bash
sudo systemctl status myvina
journalctl -u myvina -f
```

## 5. Updating later

From your local machine:

```bash
rsync -avz --delete \
  --exclude '.git/' \
  --exclude '.venv/' \
  --exclude '__pycache__/' \
  ./ ubuntu@47.129.171.216:~/myvina/
```

Then on the server:

```bash
cd ~/myvina
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart myvina
journalctl -u myvina -n 100
```
