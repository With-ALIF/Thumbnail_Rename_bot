# Thumbnail Rename Bot 🤖

![Python](https://img.shields.io/badge/Python-3.12+-blue)
![Telegram](https://img.shields.io/badge/Telegram-Bot-green)
![License](https://img.shields.io/badge/License-MIT-yellow)

A modular Telegram bot built with **python-telegram-bot** that lets users **rename PDFs**, **set custom thumbnails**, **download PDFs from public links** (Google Drive, Dropbox, GitHub, and direct PDF URLs) with live progress tracking, and **bulk-download every file from a public Google Drive folder**.

---

## Features

- 📄 **PDF Rename & Custom Thumbnail:** Upload any PDF, rename it dynamically, and attach a custom thumbnail (sent with a bold caption).
- 🔗 **Universal Public PDF Link Downloader:** Send a direct `.pdf` link or public Google Drive, Dropbox, or GitHub link — the bot downloads it and automatically applies your saved thumbnail.
- 📂 **Google Drive Folder Bulk Download:** Send a public Google Drive folder link and the bot lists every file (including subfolders), downloads them one by one, and sends each file to the chat. Google Docs, Sheets, and Slides are exported as PDF. Up to 50 files per request and 50 MB per file.
- 📊 **Live Progress Tracking:** Shows `+10%` progress bar updates for large files (`>= 2 MB`) and clean status feedback for smaller files.
- 🩺 **Owner-Only `/health` Command:** Admin-restricted health & usage statistics (`Bot Status`, `Total Users`, `Today's New Users`) stored in JSON.
- ❓ **User Commands:** `/start` and `/help` for easy onboarding.
- 🌐 **24/7 Cloud Ready:** Built-in HTTP keep-alive server (`PORT`) with `render.yaml` and `Procfile` for Render + UptimeRobot deployment.

---

## Project Structure

```bash
├── bot/
│   ├── __init__.py
│   ├── config.py        # Loads environment variables (.env)
│   ├── downloader.py    # Public URL PDF downloader & normalizer
│   ├── gdrive.py        # Google Drive folder listing & bulk downloader
│   ├── handlers.py      # Telegram command, message & callback handlers
│   ├── keepalive.py     # Lightweight HTTP server for Render / UptimeRobot
│   ├── progress.py      # 10% step progress reporter for large files
│   ├── services.py      # PDF & thumbnail download/send helpers
│   ├── stats.py         # JSON-backed user & /start statistics
│   └── storage.py       # JSON-backed per-user preferences
├── main.py              # Bot entry point
├── requirements.txt
├── render.yaml
├── Procfile
├── .env.example
└── .gitignore
```

---

## Setup & Local Run

1. **Clone the repository**
   ```bash
   git clone https://github.com/With-ALIF/Thumbnail_Rename_bot.git
   cd Thumbnail_Rename_bot
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**
   Copy `.env.example` to `.env` and set your values:
   ```env
   BOT_TOKEN=telegram_bot_token
   ADMIN_ID=6116531997
   BACKUP_CHANNEL_ID=-1002649207866
   BACKUP_MESSAGE_ID=251
   API_ID= 32170867
   API_HASH= Telegram_API_HASH_Token
   ```

4. **Run the bot**
   ```bash
   python main.py
   ```

---

## Deploy 24/7 on Render + UptimeRobot

1. Push your code to **GitHub** (`.env` is excluded via `.gitignore`).
2. On **Render**, create a new **Web Service** connected to your repository:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python main.py`
   - **Environment Variables:** Add `BOT_TOKEN`, `ADMIN_ID`, `BACKUP_CHANNEL_ID`, and `BACKUP_MESSAGE_ID`.
3. On **UptimeRobot**, add an `HTTP(s)` monitor pointing to your Render service URL (e.g. `https://your-app.onrender.com`) with a 5-minute interval.

> **Note:** Render free-tier local files (`user_data.json`, `stats.json`) are ephemeral and reset on redeploy/restart.
