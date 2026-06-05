# Personal Finance Sheets Bot

A fully decoupled, standalone Telegram bot that authenticates with the Google Sheets API to append financial records, parse e-statements (PDF/CSV), and provide real-time transaction tracking and categorization. 

With built-in AI integrations (Google Gemini / 9Router), it intelligently analyzes receipts and bank statements, extracting merchants, amounts, and dates automatically.

## 🌟 Features

* **Manual Quick Entry:** Log transactions instantly via text (e.g., `Starbucks 65000`).
* **Automated Statement Parsing:** Upload BCA e-Statements in `.pdf` or `.csv` format directly to the chat. The bot uses AI parsing (via Gemini or 9Router) to extract all transaction blocks, categorizes them, and filters out personal transfers.
* **AI Receipt OCR:** Send a photo of a receipt or screenshot of a statement, and the bot will use AI Vision models to seamlessly extract structured transaction data.
* **Interactive Categorization:** Easily correct or confirm categories and transaction types (Income/Expense) using Telegram inline buttons before they are committed to Google Sheets.
* **Live Financial Summaries:** Get real-time monthly stats, net flow, and top spending categories via the `/stats` or `/summary` command.
* **Scheduled Alerts & Reports:** Run daily/weekly notification jobs (via `cron_alerts.py` and `generate_report.py`).
* **Easy Deployment:** Includes out-of-the-box configurations for Docker, PM2, and Native Systemd.

## 🚀 Getting Started

### Prerequisites

You will need:
1. **A Telegram Bot Token** (Create one via [@BotFather](https://t.me/BotFather))
2. **Google Sheets API Credentials** (OAuth Client ID / Service Account)
3. Python 3.10+ (if running natively) or Docker.

### Configuration

Create a `.env` file in the root directory (make sure this is never committed to source control!):

```env
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
SPREADSHEET_ID=your_google_spreadsheet_id

# Optional AI Features Integration
GEMINI_API_KEY=your_gemini_api_key
NINEROUTER_API_KEY=your_ninerouter_api_key
NINEROUTER_BASE_URL=http://localhost:20128/v1
NINEROUTER_MODEL=kr/MiniMax-M2.5
```

If you are using OAuth flow for Google Sheets, ensure your `client_secret_*.json` is in the root directory. When you run the bot locally for the first time, it will prompt you to authorize and generate a `token.json` file.

## 💻 Usage

* `/start` or `/help` - View the welcome message and available commands.
* `/stats`, `/summary`, or `/report` - Pull current month data from Sheets for totals and category analysis.
* **Text Entry:** Send a simple text message like `Grabfood 45000` to log an expense.
* **Upload Document:** Drop a `.pdf` or `.csv` statement in the chat.
* **Upload Image:** Send a photo of a receipt to automatically parse and log.

## 🛠 Server Deployment Guide

Since sensitive files like `.env` and Google API credentials are intentionally ignored by Git for security, follow these simple steps to deploy your bot onto a Linux server (VPS / Google Cloud VM).

### Step 1: Clone the Repository on your Server

SSH into your server and clone the project repository:

```bash
git clone https://github.com/Vulperize/Personal-finance-sheets.git
cd Personal-finance-sheets
```

### Step 2: Securely Transfer your Configuration & Credentials

Because credentials are not stored in Git, you must transfer your local `.env` and authorization tokens to the server's project directory. You can use `scp`, `rsync`, or simply create the files directly using `nano`:

1. **`.env`**: Contains your Telegram Bot Token, Database credentials, and Gemini/9Router keys.
2. **`token.json`**: Pre-authorized user tokens for accessing Google Sheets.
3. **`client_secret_*.json`** *(Optional if token.json is active)*: OAuth client secret credentials.

Example using `nano` on the server:
```bash
nano .env
# Paste your local .env contents, then save (Ctrl+O, Enter, Ctrl+X)

nano token.json
# Paste your local token.json contents, then save
```

---

### Step 3: Choose your Deployment Method

We provide configuration files ready out-of-the-box for **Docker**, **PM2**, and **Systemd**. Choose the one that best fits your server stack.

#### Option A: Deployment via Docker Compose (Recommended)

Docker isolates the Python runtime and dependencies automatically.

1. Ensure Docker and Docker Compose are installed on your server.
2. Launch the container in detached background mode:
   ```bash
   docker compose up -d
   ```
3. Check live logs to verify authentication succeeds:
   ```bash
   docker compose logs -f
   ```
*(Note: `docker-compose.yml` mounts the project directory as a volume so automatic refreshes to `token.json` persist safely across container restarts).*

#### Option B: Deployment via PM2 Process Manager

If you already manage Node.js/Python applications using PM2:

1. Install Python 3 dependencies natively:
   ```bash
   sudo apt update && sudo apt install python3-pip python3-venv -y
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```
2. Start the bot using the included ecosystem file:
   ```bash
   pm2 start ecosystem.config.js
   ```
3. Save the active PM2 list to automatically restart on server reboots:
   ```bash
   pm2 save
   ```
4. View real-time logs:
   ```bash
   pm2 logs personal-finance-bot
   ```

#### Option C: Native Systemd Background Service

To run as a highly robust native Linux background service without external managers:

1. Create a service file:
   ```bash
   sudo nano /etc/systemd/system/finance-bot.service
   ```
2. Paste the following configuration (adjust `/path/to/Personal-finance-sheets` to your actual absolute directory path):
   ```ini
   [Unit]
   Description=Personal Finance Telegram Bot Service
   After=network.target

   [Service]
   Type=simple
   User=root
   WorkingDirectory=/path/to/Personal-finance-sheets
   ExecStart=/path/to/Personal-finance-sheets/venv/bin/python standalone_bot.py
   Restart=always
   RestartSec=10
   Environment=PYTHONUNBUFFERED=1

   [Install]
   WantedBy=multi-user.target
   ```
3. Enable and start the service:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable finance-bot
   sudo systemctl start finance-bot
   ```
4. Monitor active service status and logs:
   ```bash
   sudo systemctl status finance-bot
   journalctl -u finance-bot.service -f
   ```

## 📜 License

This project is intended for personal use. Feel free to modify and adapt it for your own financial tracking workflow.
