import io
import os
import re
import csv
import json
import time
from datetime import datetime
from dotenv import load_dotenv

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.exceptions import RefreshError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import telebot
from telebot import types

load_dotenv()

# Google Sheets Configuration
SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
SPREADSHEET_ID = os.getenv("SPREADSHEET_ID", "1Ou3eNm3aVXKWZZiM3RCDloPUZ7z09lKYnIeRocbjY7M")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN) if TELEGRAM_BOT_TOKEN else None

def get_sheets_service():
    """Retrieve pre-authorized Google Sheets API credentials instance cleanly."""
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError:
                print("⚠️ Refresh token revoked or expired. Attempting to re-authorize.")
                creds = None
        if not creds:
            secret_file = 'credentials.json'
            if not os.path.exists(secret_file):
                for f in os.listdir('.'):
                    if f.startswith('client_secret_') and f.endswith('.json'):
                        secret_file = f
                        break
            if not os.path.exists(secret_file):
                print("ERROR: OAuth client secret file not found.")
                return None
            flow = InstalledAppFlow.from_client_secrets_file(secret_file, SCOPES)
            try:
                creds = flow.run_local_server(port=0)
            except Exception as e:
                print(f"⚠️ Could not open local browser (headless environment?). Error: {e}")
                print("Please run this script on a machine with a web browser to generate token.json, then upload it.")
                return None
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('sheets', 'v4', credentials=creds)

def append_to_sheet(service, tab_name, row_values):
    """Safely append row block array directly below the active data boundary."""
    try:
        if row_values and not isinstance(row_values[0], list):
            values = [row_values]
        else:
            values = row_values
            
        if not values:
            return True

        body = {'values': values}
        service.spreadsheets().values().append(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{tab_name}!A2",
            valueInputOption='USER_ENTERED',
            insertDataOption='INSERT_ROWS',
            body=body
        ).execute()
        return True
    except HttpError as err:
        print(f"Google Sheets append exception targeting tab {tab_name}: {err}")
        return False

def parse_bca_amount(amount_str: str) -> float:
    """Normalize extracted BCA numeric currency representations cleanly."""
    clean = re.sub(r"\b(Rp|IDR|DB|CR)\b", "", amount_str, flags=re.IGNORECASE)
    clean = clean.replace(" ", "").strip()
    if not clean:
        return 0.0
    if re.search(r"\.\d{2}$", clean):
        clean = clean.replace(",", "")
    else:
        clean = clean.replace(".", "").replace(",", ".")
    try:
        return float(clean)
    except Exception:
        return 0.0

# Categorization rules heuristics mapping matching our custom schema tier
DEFAULT_CATEGORIES = {
    "Food & Dining": ["starbucks", "mcdonalds", "kfc", "resto", "cafe", "food", "dining", "grabfood", "gofood", "shopeefood", "bakmi", "sate", "warung", "kopi"],
    "Transportation": ["grab", "gojek", "gocar", "goride", "bluebird", "taxi", "spbu", "shell", "pertamina", "parkir", "parking", "tol", "toll", "kereta", "mrt", "bensin"],
    "Entertainment": ["netflix", "spotify", "cinema", "xxi", "cgv", "game", "steam", "apple", "google", "konser", "tiket"],
    "Shopping": ["tokopedia", "shopee", "blibli", "lazada", "indomaret", "alfamart", "superindo", "uniqlo", "zara", "belanja", "mart", "shop", "store", "qris"],
    "Bills & Utilities": ["pln", "listrik", "pdam", "air", "telkomsel", "indosat", "internet", "pulsa", "tagihan", "asuransi"],
}

def resolve_category(merchant_text: str) -> str:
    clean_text = merchant_text.lower()
    for cat_name, keywords in DEFAULT_CATEGORIES.items():
        if any(kw in clean_text for kw in keywords):
            return cat_name
    return "General"

# In-memory store for interactive manual transaction confirmation
PENDING_ENTRIES = {}

@bot.callback_query_handler(func=lambda call: call.data.startswith(('submit_', 'edit_', 'setcat_', 'cancel_')))
def handle_confirmation_callbacks(call):
    parts = call.data.split('_', 2)
    action = parts[0]
    entry_id = parts[1]
    
    if entry_id not in PENDING_ENTRIES:
        bot.answer_callback_query(call.id, "⚠️ Transaction session expired or already processed.", show_alert=True)
        try:
            bot.edit_message_text("⚠️ <i>Transaction session expired.</i>", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML")
        except Exception:
            pass
        return

    entry = PENDING_ENTRIES[entry_id]
    service = get_sheets_service()

    if action == 'cancel':
        del PENDING_ENTRIES[entry_id]
        bot.edit_message_text("❌ <b>Transaction Canceled.</b>", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML")
        bot.answer_callback_query(call.id, "Canceled.")
        return

    elif action == 'submit':
        if not service:
            bot.answer_callback_query(call.id, "⚠️ System Error: Google Sheets API disconnected.", show_alert=True)
            return

        bot.edit_message_text("⏳ <i>Committing validated row to Google Sheets...</i>", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML")
        
        merchant = entry['merchant']
        amount = entry['amount']
        is_inc = entry['is_income']
        cat_src = entry['category_or_source']
        now_str = entry['now_str']
        date_str = entry['date_str']

        if is_inc:
            row_data = [now_str, date_str, cat_src, merchant, amount]
            success = append_to_sheet(service, "Income", row_data)
            target_tab = f"Income ({cat_src})"
        else:
            row_data = [now_str, date_str, merchant, amount, cat_src]
            success = append_to_sheet(service, "Expenses", row_data)
            target_tab = f"Expenses ({cat_src})"

        if success:
            del PENDING_ENTRIES[entry_id]
            reply_text = (
                f"✅ <b>Successfully Appended to Sheets!</b>\n\n"
                f"🏪 <b>Item/Source:</b> <code>{merchant}</code>\n"
                f"💵 <b>Amount:</b> <code>Rp {amount:,.2f}</code>\n"
                f"📂 <b>Target Tab:</b> <code>{target_tab}</code>\n"
                f"🔗 <a href='https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit'>Open Spreadsheet</a>"
            )
            bot.edit_message_text(reply_text, chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML", disable_web_page_preview=True)
            bot.answer_callback_query(call.id, "Success!")
        else:
            bot.edit_message_text("⚠️ Failed to append line item to Google Sheets instance.", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML")
            bot.answer_callback_query(call.id, "Failed.")

    elif action == 'edit':
        markup = types.InlineKeyboardMarkup(row_width=1)
        
        # Add Income options
        markup.add(
            types.InlineKeyboardButton("🟢 Set: Income (Workplace 1)", callback_data=f"setcat_{entry_id}_inc_Workplace 1"),
            types.InlineKeyboardButton("🟢 Set: Income (Workplace 2)", callback_data=f"setcat_{entry_id}_inc_Workplace 2")
        )
        
        # Add Expense Categories
        for cat_name in list(DEFAULT_CATEGORIES.keys()) + ["General"]:
            markup.add(types.InlineKeyboardButton(f"🔴 Set: {cat_name}", callback_data=f"setcat_{entry_id}_exp_{cat_name}"))
            
        markup.add(types.InlineKeyboardButton("⬅️ Back to Summary", callback_data=f"setcat_{entry_id}_back"))
        
        edit_msg = (
            f"✏️ <b>Recategorize Entry</b>\n\n"
            f"Current selection: <code>{entry['category_or_source']}</code> ("
            f"{'Income' if entry['is_income'] else 'Expense'})\n\n"
            f"<i>Tap an option below to update:</i>"
        )
        bot.edit_message_text(edit_msg, chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML", reply_markup=markup)
        bot.answer_callback_query(call.id)

    elif action == 'setcat':
        if len(parts) > 2 and parts[2] == 'back':
            pass
        else:
            subparts = parts[2].split('_', 1)
            t_flag = subparts[0]
            new_val = subparts[1]
            entry['is_income'] = (t_flag == 'inc')
            entry['category_or_source'] = new_val

        merchant = entry['merchant']
        amount = entry['amount']
        is_income = entry['is_income']
        category_or_source = entry['category_or_source']

        type_lbl = "📈 Income" if is_income else "📉 Expense"
        lbl_field = "Source" if is_income else "Category"
        
        summary_text = (
            f"❓ <b>Confirm Transaction Entry</b>\n\n"
            f"🏪 <b>Description:</b> <code>{merchant}</code>\n"
            f"💵 <b>Amount:</b> <code>Rp {amount:,.2f}</code>\n"
            f"🏷️ <b>Type:</b> {type_lbl}\n"
            f"📂 <b>{lbl_field}:</b> <code>{category_or_source}</code>\n\n"
            f"<i>Does this look correct? Choose an action below:</i>"
        )

        markup = types.InlineKeyboardMarkup(row_width=2)
        btn_confirm = types.InlineKeyboardButton("✅ Confirm & Submit", callback_data=f"submit_{entry_id}")
        btn_edit = types.InlineKeyboardButton("✏️ Edit Type/Category", callback_data=f"edit_{entry_id}")
        btn_cancel = types.InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{entry_id}")
        markup.add(btn_confirm)
        markup.add(btn_edit, btn_cancel)

        bot.edit_message_text(summary_text, chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="HTML", reply_markup=markup)
        bot.answer_callback_query(call.id, "Updated details.")

@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    welcome_text = (
        "✨ <b>Welcome to Standalone Google Sheets Copilot!</b> ✨\n\n"
        "I am your fully decoupled ledger bot writing transactions straight to your configured Google Spreadsheet template.\n\n"
        "📝 <b>Manual Direct Input Examples:</b>\n"
        "• <code>Starbucks 65000</code> <i>(Logged directly to Expenses tab)</i>\n"
        "• <code>Gaji Ekasurya 15000000</code> <i>(Logged directly to Income tab as Workplace 1)</i>\n"
        "• <code>Bonus Tahunan 5000000</code> <i>(Logged directly to Income tab as Workplace 2)</i>\n\n"
        "📊 <b>Analytics & Querying:</b>\n"
        "• Send /stats or /summary to pull live monthly totals, top category spent, and net flow directly from your Sheets!\n\n"
        "📄 <b>Instant e-Statement Ingestion:</b>\n"
        "Drop your BCA <code>.pdf</code> or <code>.csv</code> bank statement straight into this chat. I will parse every entry, apply Ekasurya income allocation logic, convert currencies to IDR cleanly, and append all valid rows in real-time!"
    )
    bot.reply_to(message, welcome_text, parse_mode="HTML")

@bot.message_handler(commands=['stats', 'summary', 'report'])
def send_summary_report(message):
    """Pull current month data from Sheets to calculate totals and highest category spending."""
    status_msg = bot.reply_to(message, "📊 <i>Querying live ledger data from Google Sheets...</i>", parse_mode="HTML")
    service = get_sheets_service()
    if not service:
        bot.edit_message_text("⚠️ <b>System Error:</b> Google Sheets API connection unavailable.", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
        return

    try:
        exp_result = service.spreadsheets().values().get(spreadsheetId=SPREADSHEET_ID, range='Expenses!A2:E').execute()
        inc_result = service.spreadsheets().values().get(spreadsheetId=SPREADSHEET_ID, range='Income!A2:E').execute()
        
        exp_rows = exp_result.get('values', [])
        inc_rows = inc_result.get('values', [])

        now = datetime.now()
        target_month = now.month
        target_year = now.year
        month_name = now.strftime("%B %Y")

        total_expenses = 0.0
        total_income = 0.0
        cat_totals = {}

        for row in exp_rows:
            if len(row) > 3:
                date_str = str(row[1]).strip()
                amt_str = str(row[3]).strip()
                cat_str = str(row[4]).strip() if len(row) > 4 else "General"
                
                parts = date_str.split('/')
                if len(parts) >= 3:
                    try:
                        p0, p1, y = int(parts[0]), int(parts[1]), int(parts[2])
                        m = p0 if p0 <= 12 else p1
                        if m == target_month and y == target_year:
                            val_str = amt_str.replace('Rp', '').replace('IDR', '').replace(',', '').strip()
                            amt = float(val_str)
                            total_expenses += amt
                            cat_totals[cat_str] = cat_totals.get(cat_str, 0.0) + amt
                    except Exception:
                        pass

        for row in inc_rows:
            if len(row) > 4:
                date_str = str(row[1]).strip()
                amt_str = str(row[4]).strip()
                
                parts = date_str.split('/')
                if len(parts) >= 3:
                    try:
                        p0, p1, y = int(parts[0]), int(parts[1]), int(parts[2])
                        m = p0 if p0 <= 12 else p1
                        if m == target_month and y == target_year:
                            val_str = amt_str.replace('Rp', '').replace('IDR', '').replace(',', '').strip()
                            amt = float(val_str)
                            total_income += amt
                    except Exception:
                        pass

        sorted_cats = sorted(cat_totals.items(), key=lambda item: item[1], reverse=True)
        top_cat_text = "None yet"
        if sorted_cats and sorted_cats[0][1] > 0:
            top_cat_text = f"<b>{sorted_cats[0][0]}</b> (Rp {sorted_cats[0][1]:,.2f})"

        report_text = (
            f"📊 <b>Monthly Finance Overview</b>\n"
            f"📅 <b>Period:</b> {month_name}\n\n"
            f"📈 <b>Total Income:</b> <code>Rp {total_income:,.2f}</code>\n"
            f"📉 <b>Total Expenses:</b> <code>Rp {total_expenses:,.2f}</code>\n"
            f"💰 <b>Net Flow:</b> <code>Rp {total_income - total_expenses:,.2f}</code>\n\n"
            f"🔥 <b>Top Category Spent:</b>\n• {top_cat_text}\n\n"
        )

        if sorted_cats:
            report_text += "📂 <b>Category Breakdown:</b>\n"
            for cat, amt in sorted_cats:
                if amt > 0:
                    report_text += f"• <i>{cat}</i>: Rp {amt:,.2f}\n"

        report_text += f"\n🔗 <a href='https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit'>View Live Spreadsheet</a>"

        bot.edit_message_text(report_text, chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML", disable_web_page_preview=True)

    except Exception as e:
        print(f"Error compiling summary report: {e}")
        bot.edit_message_text("⚠️ <b>Error compiling monthly summary report from spreadsheet contents.</b>", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")


@bot.message_handler(content_types=['document'])
def handle_docs(message):
    """Parse BCA PDF/CSV e-Statements natively appending block outputs to sheet ranges."""
    try:
        file_info = bot.get_file(message.document.file_id)
        filename = message.document.file_name or ""
        lower_name = filename.lower()

        if not (lower_name.endswith(".csv") or lower_name.endswith(".pdf")):
            bot.reply_to(message, "⚠️ Supported ingestion targets are standard BCA e-Statement <code>.pdf</code> or <code>.csv</code> files.", parse_mode="HTML")
            return

        status_msg = bot.reply_to(message, "⏳ <b>Ingesting statement...</b>\nAuthenticating connection with Google Sheets API...", parse_mode="HTML")
        service = get_sheets_service()
        if not service:
            bot.edit_message_text("⚠️ <b>System Error:</b> Google Sheets connection parameters uninitialized.", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
            return

        bot.edit_message_text("⏳ <b>Downloading & parsing transactional contents...</b>", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
        downloaded_file = bot.download_file(file_info.file_path)
        content_bytes = downloaded_file

        imported_inc = 0
        imported_exp = 0
        skipped = 0
        now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")

        income_rows_batch = []
        expense_rows_batch = []

        if lower_name.endswith(".pdf"):
            try:
                import pypdf
            except ImportError:
                bot.edit_message_text("⚠️ <b>Library offline:</b> <code>pypdf</code> module missing on server instance.", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
                return

            reader = pypdf.PdfReader(io.BytesIO(content_bytes))
            
            year_match = re.search(r"\b(20\d{2})\b", filename)
            default_year = int(year_match.group(1)) if year_match else datetime.now().year

            ninerouter_key = os.getenv("NINEROUTER_API_KEY", "").strip()
            ninerouter_base = os.getenv("NINEROUTER_BASE_URL", "http://localhost:20128/v1").strip()
            ninerouter_model = os.getenv("NINEROUTER_MODEL", "kr/MiniMax-M2.5").strip()
            gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
            
            if ninerouter_key or gemini_key:
                provider_name = f"9Router ({ninerouter_model})" if ninerouter_key else "Gemini AI"
                bot.edit_message_text(f"⏳ <b>Reconstructing tabular statement columns via {provider_name}...</b>", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
                
                client = None
                gen_config = None
                if gemini_key:
                    from google import genai
                    from google.genai import types
                    client = genai.Client(api_key=gemini_key)
                    gen_config = types.GenerateContentConfig(
                        response_mime_type="application/json",
                        max_output_tokens=8192,
                        temperature=0.1
                    )
                
                chunk_size = 10
                chunks = []
                for idx_start in range(0, len(reader.pages), chunk_size):
                    chunk_pages = reader.pages[idx_start:idx_start+chunk_size]
                    chunk_text = ""
                    for offset, p in enumerate(chunk_pages):
                        chunk_text += f"--- PAGE {idx_start+offset+1} ---\n" + (p.extract_text() or "") + "\n\n"
                    if chunk_text.strip():
                        chunks.append((idx_start+1, min(idx_start+chunk_size, len(reader.pages)), chunk_text))
                        
                total_chunks = len(chunks)
                import time
                import requests
                for idx_chunk, (start_p, end_p, c_text) in enumerate(chunks):
                    bot.edit_message_text(f"⏳ <b>Reconstructing statement chunk {idx_chunk+1}/{total_chunks} (Pages {start_p}-{end_p}) via {provider_name}...</b>", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
                    
                    pdf_prompt = (
                        f"Analyze the following extracted raw text from pages {start_p} to {end_p} of a bank e-statement. "
                        "Reconstruct the layout to identify every single genuine financial transaction row accurately. "
                        "For each transaction found, extract and output the following JSON fields precisely:\n"
                        "1. 'date': The formatted transaction date strictly as 'MM/DD/YYYY' (use the statement year or infer if missing).\n"
                        "2. 'merchant': Clean merchant description or transfer beneficiary details.\n"
                        "3. 'amount': The absolute positive numeric mutation amount (do not include currency symbols).\n"
                        "4. 'is_income': true if the transaction represents money received (Credit/CR), false if it is an outgoing payment/expense (Debit/DB).\n"
                        "5. 'category': A suggested standard category (e.g., Food & Dining, Utilities, Transfer, Income, General).\n"
                        "CRITICAL INSTRUCTIONS:\n"
                        "- Exclude all page headers, footers, account running total balances, or summary blocks.\n"
                        "- Automatically identify and exclude any transactions that represent self-transfers between the user's personal accounts or e-wallets (e.g. transfers containing 'Nur Iman Affandi', 'GOPAY', 'OVO', 'ShopeePay', or personal secondary bank transfers).\n"
                        "Respond strictly in valid JSON format as a JSON array of objects exactly as follows:\n"
                        "[\n"
                        "  {\"date\": \"05/12/2026\", \"merchant\": \"Superindo\", \"amount\": 185000.0, \"is_income\": false, \"category\": \"Groceries\"}\n"
                        "]\n"
                        "Do not include markdown codeblocks, conversational text, or extraneous wrappers.\n\n"
                        f"Chunk Content:\n{c_text}"
                    )
                    
                    # Proactively pace requests if there are many chunks to respect RPM constraints
                    if idx_chunk > 0 and total_chunks > 5:
                        time.sleep(3)
                        
                    res_text = ""
                    if ninerouter_key:
                        url = f"{ninerouter_base.rstrip('/')}/chat/completions"
                        headers = {
                            "Authorization": f"Bearer {ninerouter_key}",
                            "Content-Type": "application/json"
                        }
                        payload = {
                            "model": ninerouter_model,
                            "messages": [{"role": "user", "content": pdf_prompt}],
                            "temperature": 0.1,
                            "stream": False
                        }
                        try:
                            resp = requests.post(url, headers=headers, json=payload, timeout=120)
                            print(f"9Router status code: {resp.status_code}")
                            if resp.status_code == 404 and "<!DOCTYPE html>" in resp.text:
                                alt_url = url.replace("/v1/chat/completions", "/api/v1/chat/completions")
                                print(f"9Router returned 404 webpage. Retrying alternate subpath: {alt_url}")
                                resp = requests.post(alt_url, headers=headers, json=payload, timeout=120)
                                print(f"9Router alternate status code: {resp.status_code}")
                                
                            if resp.status_code == 200:
                                r_text_str = resp.text.strip()
                                if r_text_str.startswith("data:"):
                                    acc_str = ""
                                    for sse_line in r_text_str.splitlines():
                                        sse_line = sse_line.strip()
                                        if sse_line.startswith("data:"):
                                            sse_data = sse_line[5:].strip()
                                            if sse_data == "[DONE]":
                                                continue
                                            try:
                                                chunk_j = json.loads(sse_data)
                                                acc_str += chunk_j.get("choices", [{}])[0].get("delta", {}).get("content", "")
                                            except Exception:
                                                pass
                                    res_text = acc_str.strip()
                                    print(f"9Router SSE Stream successfully reconstructed ({len(res_text)} chars)")
                                else:
                                    try:
                                        r_json = resp.json()
                                        res_text = r_json.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
                                    except Exception as e_dec:
                                        print(f"9Router JSON decode fallback triggered: {e_dec}. Raw response body: {resp.text[:500]}")
                                        res_text = resp.text.strip()
                            else:
                                print(f"9Router error status {resp.status_code}: {resp.text[:500]}")
                        except Exception as e_nr:
                            print(f"9Router exception: {e_nr}")
                            
                    # Seamless failover to direct Google client SDK if 9Router returned empty response or errored out
                    if not res_text and client:
                        print(f"Chunk {idx_chunk+1}: Failing over to direct Google GenAI SDK routes...")
                        bot.edit_message_text(f"⏳ <b>Reconstructing statement chunk {idx_chunk+1}/{total_chunks} (Pages {start_p}-{end_p}) via Direct Gemini Fallback...</b>", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
                        response = None
                        max_retries = 2
                        for attempt in range(max_retries + 1):
                            try:
                                response = client.models.generate_content(
                                    model="gemini-2.5-flash",
                                    contents=pdf_prompt,
                                    config=gen_config
                                )
                                break
                            except Exception as e_model:
                                err_str = str(e_model)
                                print(f"Chunk {idx_chunk+1} direct SDK error (gemini-2.5-flash) on attempt {attempt+1}: {err_str}")
                                
                                # Sequentially test GA candidate model endpoints to bypass v1beta API compatibility gaps
                                fallback_candidates = ["gemini-2.0-flash", "gemini-1.5-flash-latest", "gemini-1.5-flash-8b", "gemini-1.5-flash-002"]
                                for fb_model in fallback_candidates:
                                    print(f"Chunk {idx_chunk+1}: Instantly attempting {fb_model} fallback channel...")
                                    try:
                                        response = client.models.generate_content(
                                            model=fb_model,
                                            contents=pdf_prompt,
                                            config=gen_config
                                        )
                                        break
                                    except Exception as e_fb:
                                        print(f"Chunk {idx_chunk+1} direct SDK error ({fb_model} fallback): {e_fb}")
                                        response = None
                                        
                                if response:
                                    break
                                    
                                if "429" in err_str or "quota" in err_str.lower() or "exhausted" in err_str.lower():
                                    delay = 15
                                    delay_match = re.search(r'retryDelay\':\s*\'(\d+)s\'', err_str)
                                    if delay_match:
                                        delay = int(delay_match.group(1)) + 2
                                    print(f"Rate limit detected. Sleeping for {delay} seconds before retrying loop...")
                                    time.sleep(delay)
                                    if attempt < max_retries:
                                        continue
                                break
                        res_text = response.text.strip() if response and response.text else ""
                                
                    if not res_text:
                        continue
                        
                    clean_text = re.sub(r'^```(?:json)?', '', res_text, flags=re.MULTILINE|re.IGNORECASE)
                    clean_text = re.sub(r'```$', '', clean_text, flags=re.MULTILINE).strip()
                    
                    start_idx = clean_text.find("[")
                    end_idx = clean_text.rfind("]")
                    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                        clean_text = clean_text[start_idx:end_idx+1]
                        
                    try:
                        items = json.loads(clean_text)
                    except Exception as e_json:
                        print(f"Chunk {idx_chunk+1} partial recovery triggered: {e_json}")
                        items = []
                        object_blocks = re.findall(r'\{[^{}]*?"date"[^{}]*?\}', res_text, flags=re.DOTALL|re.IGNORECASE)
                        for block in object_blocks:
                            try:
                                items.append(json.loads(block))
                            except Exception:
                                pass
                                
                    if isinstance(items, dict):
                        items = [items]
                    elif not isinstance(items, list):
                        items = []
                        
                    for item in items:
                        dt = item.get("date", f"01/01/{default_year}")
                        merch = item.get("merchant", "Statement Entry")
                        amt = float(item.get("amount", 0.0))
                        inc = bool(item.get("is_income", False))
                        cat = item.get("category", "General")
                        
                        desc_clean = merch.lower().replace(" ", "")
                        if "nurimanaffandi" in desc_clean or all(p in merch.lower() for p in ["nur", "iman", "affandi"]):
                            skipped += 1
                            continue
                            
                        if inc:
                            src = "Workplace 1" if "ekasurya" in merch.lower() else "Workplace 2"
                            income_rows_batch.append([now_str, dt, src, merch, amt])
                            imported_inc += 1
                        else:
                            expense_rows_batch.append([now_str, dt, merch, amt, cat])
                            imported_exp += 1
                        
            else:
                # Extract lines across all pages, splitting text properly
                raw_lines = []
                for page in reader.pages:
                    text = page.extract_text() or ""
                    for line in text.splitlines():
                        cl = line.strip()
                        if cl:
                            raw_lines.append(cl)

                # Accumulate transaction blocks statefully
                tx_blocks = []
                current_date = None
                current_desc_lines = []

                # Keywords to ignore as full structural lines
                ignore_keywords = [
                    "saldo awal", "saldo akhir", "mutasi rekening", "halaman", 
                    "keterangan", "tanggal", "pt bank central", "kcp ", "cabang ", 
                    "bersambung ke halaman", "lanjutan dari halaman", "saldo mutasi"
                ]

                for line in raw_lines:
                    lower_line = line.lower()
                    if any(kw in lower_line for kw in ignore_keywords):
                        continue
                    
                    # Check if line contains a transaction date pattern DD/MM
                    date_match = re.search(r"\b(\d{2}/\d{2})\b", line)
                    if date_match:
                        # Save previous completed block
                        if current_date and current_desc_lines:
                            tx_blocks.append((current_date, " ".join(current_desc_lines)))
                        
                        current_date = date_match.group(1)
                        current_desc_lines = [line]
                    else:
                        # Continuation of active transaction block
                        if current_date:
                            current_desc_lines.append(line)

                # Flush final accumulated block
                if current_date and current_desc_lines:
                    tx_blocks.append((current_date, " ".join(current_desc_lines)))

                for date_str_raw, chunk in tx_blocks:
                    if "saldo" in chunk.lower() or "bersambung" in chunk.lower():
                        continue

                    parts = date_str_raw.split("/")
                    try:
                        day, month = int(parts[0]), int(parts[1])
                        date_formatted = f"{month:02d}/{day:02d}/{default_year}"
                    except Exception:
                        continue

                    amount_strs = re.findall(r"\b(\d{1,3}(?:,\d{3})*\.\d{2}|\d{1,3}(?:\.\d{3})*,\d{2})\b", chunk)
                    if not amount_strs:
                        amount_strs = re.findall(r"\b(\d{1,3}(?:\.\d{3})+|\d{1,3}(?:,\d{3})+)\b", chunk)
                    if not amount_strs:
                        continue

                    valid_amounts = [parse_bca_amount(a) for a in amount_strs if parse_bca_amount(a) > 0]
                    if not valid_amounts:
                        continue

                    # Identify credit vs debit based on explicit transaction block markers
                    is_credit = False
                    if re.search(r"\b(KR|CR|KREDIT)\b|CR\b|KR\b", chunk, flags=re.IGNORECASE):
                        is_credit = True
                        if re.search(r"\b(DB|DEBIT)\b|DB\b", chunk, flags=re.IGNORECASE):
                            # Compare indices to pick the operative mutation type indicator
                            db_idx = max(chunk.upper().rfind("DB"), chunk.upper().rfind("DEBIT"))
                            cr_idx = max(chunk.upper().rfind("CR"), chunk.upper().rfind("KREDIT"))
                            if db_idx > cr_idx:
                                is_credit = False

                    # Transaction amounts appear left of running balances, take the first valid mutation amount
                    amount = valid_amounts[0]
                    
                    desc = chunk
                    for a_str in amount_strs:
                        desc = desc.replace(a_str, "")
                    desc = re.sub(r"\b(DB|CR|KR|IDR|Rp|\d{2}/\d{2})\b", "", desc, flags=re.IGNORECASE)
                    merchant = " ".join(desc.split())[:100] or "Statement Transfer"

                    desc_clean = chunk.lower().replace(" ", "")
                    if "nurimanaffandi" in desc_clean or all(p in chunk.lower() for p in ["nur", "iman", "affandi"]) or "nur iman affandi" in chunk.lower():
                        skipped += 1
                        continue

                    if is_credit:
                        source = "Workplace 1" if "ekasurya" in merchant.lower() else "Workplace 2"
                        income_rows_batch.append([now_str, date_formatted, source, merchant, amount])
                        imported_inc += 1
                    else:
                        category = resolve_category(merchant)
                        expense_rows_batch.append([now_str, date_formatted, merchant, amount, category])
                        imported_exp += 1

        else:
            text_data = content_bytes.decode("utf-8", errors="ignore")
            reader = csv.reader(io.StringIO(text_data), delimiter=",")

            for row in reader:
                if len(row) < 4:
                    continue
                date_str_raw = row[0].strip()
                description = row[1].strip()
                amount_str = row[3].strip()

                if any("saldo" in str(cell).lower() for cell in row) or not re.match(r"^\d{2}/\d{2}/\d{4}$", date_str_raw):
                    continue

                amount = parse_bca_amount(amount_str)
                if amount == 0:
                    continue

                parts = date_str_raw.split("/")
                date_formatted = f"{parts[1]}/{parts[0]}/{parts[2]}" if len(parts) == 3 else date_str_raw

                is_credit = True
                if amount > 0 and (re.search(r"\b(DB|DEBIT)\b", description, flags=re.IGNORECASE) or "DB" in amount_str.upper() or (len(row) > 2 and "DB" in row[2].upper())):
                    is_credit = False

                desc_clean = description.lower().replace(" ", "")
                if "nurimanaffandi" in desc_clean or all(p in description.lower() for p in ["nur", "iman", "affandi"]) or "nur iman affandi" in description.lower():
                    skipped += 1
                    continue

                if is_credit:
                    source = "Workplace 1" if "ekasurya" in description.lower() else "Workplace 2"
                    income_rows_batch.append([now_str, date_formatted, source, description, amount])
                    imported_inc += 1
                else:
                    category = resolve_category(description)
                    expense_rows_batch.append([now_str, date_formatted, description, amount, category])
                    imported_exp += 1

        if income_rows_batch:
            append_to_sheet(service, "Income", income_rows_batch)
        if expense_rows_batch:
            append_to_sheet(service, "Expenses", expense_rows_batch)

        success_summary = (
            f"✅ <b>Decoupled Statement Successfully Ingested!</b>\n\n"
            f"📄 <b>Document:</b> <code>{filename}</code>\n"
            f"📈 <b>Appended Income Rows:</b> <code>{imported_inc}</code> records\n"
            f"📉 <b>Appended Expense Rows:</b> <code>{imported_exp}</code> records\n"
            f"🛑 <b>Skipped Self-Transfers:</b> <code>{skipped}</code> records\n\n"
            f"🔗 <a href='https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit'>Open Target Spreadsheet</a>"
        )
        bot.edit_message_text(success_summary, chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML", disable_web_page_preview=True)

    except Exception as e:
        print(f"Exception handling standalone document upload: {e}")
        bot.reply_to(message, "⚠️ Failed to parse uploaded document stream directly into Sheets layout.", parse_mode="HTML")

@bot.message_handler(content_types=['photo'])
def handle_photo(message):
    """Intercept receipt photos or statement screenshots to run automated OCR and extract structured details via AI Vision."""
    ninerouter_key = os.getenv("NINEROUTER_API_KEY", "").strip()
    ninerouter_base = os.getenv("NINEROUTER_BASE_URL", "http://localhost:20128/v1").strip()
    ninerouter_model = os.getenv("NINEROUTER_MODEL", "kr/MiniMax-M2.5").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    
    if not ninerouter_key and not gemini_key:
        fallback_msg = (
            "📸 <b>Photo Received!</b>\n\n"
            "AI OCR processing is currently inactive (keys unconfigured).\n"
            "Please reply with your item description and amount directly to log this record.\n"
            "Example: <code>Superindo 185000</code>"
        )
        bot.reply_to(message, fallback_msg, parse_mode="HTML")
        return
        
    provider_name = f"9Router ({ninerouter_model})" if ninerouter_key else "Gemini AI Vision"
    status_msg = bot.reply_to(message, f"⏳ <b>Processing image contents...</b>\nAnalyzing records using {provider_name}...", parse_mode="HTML")
    
    try:
        from PIL import Image
        
        # Grab the highest resolution photo version available
        file_info = bot.get_file(message.photo[-1].file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        
        prompt = (
            "Analyze this image which may be a single store receipt or a screenshot of a bank statement containing multiple transaction rows. "
            "Extract every distinct transactional line item visible. For each item, identify the primary merchant/item description, the total numeric amount, "
            "and determine if it represents an income or expense. Respond strictly in valid JSON format as a JSON array of objects exactly as follows:\n"
            "[\n"
            "  {\"merchant\": \"Store Name\", \"amount\": 150000.0, \"is_income\": false, \"category\": \"Food & Dining\"}\n"
            "]\n"
            "Do not include markdown codeblocks, backticks, or any additional conversational text."
        )
        
        res_text = ""
        if ninerouter_key:
            import base64
            import requests
            encoded_img = base64.b64encode(downloaded_file).decode('utf-8')
            url = f"{ninerouter_base.rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {ninerouter_key}",
                "Content-Type": "application/json"
            }
            payload = {
                "model": ninerouter_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded_img}"}}
                        ]
                    }
                ],
                "stream": False
            }
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=120)
                print(f"9Router Vision status code: {resp.status_code}")
                if resp.status_code == 404 and "<!DOCTYPE html>" in resp.text:
                    alt_url = url.replace("/v1/chat/completions", "/api/v1/chat/completions")
                    print(f"9Router Vision returned 404 webpage. Retrying alternate subpath: {alt_url}")
                    resp = requests.post(alt_url, headers=headers, json=payload, timeout=120)
                    print(f"9Router Vision alternate status code: {resp.status_code}")
                    
                if resp.status_code == 200:
                    r_text_str = resp.text.strip()
                    if r_text_str.startswith("data:"):
                        acc_str = ""
                        for sse_line in r_text_str.splitlines():
                            sse_line = sse_line.strip()
                            if sse_line.startswith("data:"):
                                sse_data = sse_line[5:].strip()
                                if sse_data == "[DONE]":
                                    continue
                                try:
                                    chunk_j = json.loads(sse_data)
                                    acc_str += chunk_j.get("choices", [{}])[0].get("delta", {}).get("content", "")
                                except Exception:
                                    pass
                        res_text = acc_str.strip()
                        print(f"9Router Vision SSE Stream successfully reconstructed ({len(res_text)} chars)")
                    else:
                        try:
                            r_json = resp.json()
                            res_text = r_json.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
                        except Exception as e_dec:
                            print(f"9Router Vision decode fallback triggered: {e_dec}. Raw body: {resp.text[:500]}")
                            res_text = resp.text.strip()
                else:
                    print(f"9Router Vision error status {resp.status_code}: {resp.text[:500]}")
            except Exception as e_nr:
                print(f"9Router Vision exception: {e_nr}")
                
        # Fallover seamlessly to direct SDK vision processing if 9Router failed or returned empty payload
        if not res_text and gemini_key:
            print("Vision Handler: Failing over to direct Google GenAI SDK routes...")
            status_msg = bot.edit_message_text("⏳ <b>Processing image contents...</b>\nAnalyzing records using Direct Gemini Fallback...", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
            from google import genai
            client = genai.Client(api_key=gemini_key)
            img = Image.open(io.BytesIO(downloaded_file))
            
            response = None
            fallback_candidates = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash-latest", "gemini-1.5-flash-8b", "gemini-1.5-flash-002"]
            for fb_model in fallback_candidates:
                print(f"Vision Handler: Attempting direct model route {fb_model}...")
                try:
                    response = client.models.generate_content(
                        model=fb_model,
                        contents=[prompt, img]
                    )
                    break
                except Exception as e_model:
                    print(f"Vision fallback failed for {fb_model}: {e_model}")
                    response = None
            res_text = response.text.strip() if response and response.text else ""
            
        print(f"Raw Vision response: {res_text}")
        
        # Strip markdown codeblocks completely using robust regex
        clean_text = re.sub(r'^```(?:json)?', '', res_text, flags=re.MULTILINE|re.IGNORECASE)
        clean_text = re.sub(r'```$', '', clean_text, flags=re.MULTILINE).strip()
            
        # Extract first array bracket block if any text prefixes/suffixes persist
        start_idx = clean_text.find("[")
        end_idx = clean_text.rfind("]")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            clean_text = clean_text[start_idx:end_idx+1]
        else:
            # Fallback if returned as a lone object
            s_obj = clean_text.find("{")
            e_obj = clean_text.rfind("}")
            if s_obj != -1 and e_obj != -1 and e_obj > s_obj:
                clean_text = clean_text[s_obj:e_obj+1]
                
        data = json.loads(clean_text)
        
        if isinstance(data, dict):
            items = [data]
        elif isinstance(data, list):
            items = data
        else:
            items = []
            
        if not items:
            bot.edit_message_text("⚠️ <b>No recognizable transaction rows extracted from image.</b> Please input natively.", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
            return
            
        bot.edit_message_text(f"✅ <b>AI extracted {len(items)} row(s) from image.</b> Presenting interactive confirmations:", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")
        
        for idx, item in enumerate(items):
            merchant = item.get("merchant", "Extracted Item")
            amount = float(item.get("amount", 0.0))
            is_income = bool(item.get("is_income", False))
            category_or_source = item.get("category", "General")
            
            if is_income:
                category_or_source = "Workplace 1" if "ekasurya" in merchant.lower() else "Workplace 2"
                
            now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
            date_str = datetime.now().strftime("%m/%d/%Y")
            
            # Use hyphenated key format to prevent splitting collisions during callback resolution
            entry_id = f"photo-{message.message_id}-{idx}"
            
            # Cap storage memory footprint safely
            if len(PENDING_ENTRIES) > 100:
                PENDING_ENTRIES.pop(next(iter(PENDING_ENTRIES)))
                
            PENDING_ENTRIES[entry_id] = {
                'merchant': merchant,
                'amount': amount,
                'is_income': is_income,
                'category_or_source': category_or_source,
                'now_str': now_str,
                'date_str': date_str
            }
            
            type_lbl = "📈 Income" if is_income else "📉 Expense"
            lbl_field = "Source" if is_income else "Category"
            
            summary_text = (
                f"❓ <b>Confirm Image Extraction ({idx+1}/{len(items)})</b>\n\n"
                f"🏪 <b>Description:</b> <code>{merchant}</code>\n"
                f"💵 <b>Amount:</b> <code>Rp {amount:,.2f}</code>\n"
                f"🏷️ <b>Type:</b> {type_lbl}\n"
                f"📂 <b>{lbl_field}:</b> <code>{category_or_source}</code>\n\n"
                f"<i>Does this look correct? Choose an action below:</i>"
            )

            markup = types.InlineKeyboardMarkup(row_width=2)
            btn_confirm = types.InlineKeyboardButton("✅ Confirm & Submit", callback_data=f"submit_{entry_id}")
            btn_edit = types.InlineKeyboardButton("✏️ Edit Type/Category", callback_data=f"edit_{entry_id}")
            btn_cancel = types.InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{entry_id}")
            markup.add(btn_confirm)
            markup.add(btn_edit, btn_cancel)
            
            bot.reply_to(message, summary_text, parse_mode="HTML", reply_markup=markup)
            
    except Exception as e:
        print(f"Error handling receipt/statement image: {e}")
        import traceback
        traceback.print_exc()
        bot.edit_message_text("⚠️ <b>Failed to parse image using AI vision.</b> Please input details manually.", chat_id=message.chat.id, message_id=status_msg.message_id, parse_mode="HTML")


@bot.message_handler(func=lambda message: True)
def handle_text(message):
    """Extract manually supplied text strings into pending entries awaiting inline confirmation."""
    raw_text = message.text.strip()
    if raw_text.startswith("/"):
        return

    # Split bulk entries by newline ONLY to avoid corrupting comma-formatted numbers
    fragments = raw_text.split('\n')
    valid_fragments = [f.strip() for f in fragments if f.strip()]
    
    processed_count = 0
    for idx, fragment in enumerate(valid_fragments):
        match = re.search(r"\b(\d+(?:\.\d+)?)\b", fragment)
        if not match:
            continue
            
        processed_count += 1
        amount_str = match.group(1)
        amount = float(amount_str)
        merchant = fragment.replace(amount_str, "").strip() or "Quick Entry"
        now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
        date_str = datetime.now().strftime("%m/%d/%Y")

        # Check if user explicitly provided a category suffix (e.g., "gepuk 35000 food" or "grab 50000 transport")
        explicit_category = None
        # Remove trailing parentheses or brackets if any (e.g. from users typing "food)")
        clean_merchant = re.sub(r'[\)\}\]]+$', '', merchant).strip()
        words = clean_merchant.split()
        if len(words) > 1:
            last_word = words[-1].lower()
            suffix_map = {
                "food": "Food & Dining",
                "dining": "Food & Dining",
                "makan": "Food & Dining",
                "transport": "Transportation",
                "trans": "Transportation",
                "taxi": "Transportation",
                "shopping": "Shopping",
                "shop": "Shopping",
                "belanja": "Shopping",
                "ent": "Entertainment",
                "game": "Entertainment",
                "movie": "Entertainment",
                "bills": "Bills & Utilities",
                "bill": "Bills & Utilities",
                "util": "Bills & Utilities",
                "general": "General"
            }
            if last_word in suffix_map:
                explicit_category = suffix_map[last_word]
                clean_merchant = " ".join(words[:-1]).strip() or clean_merchant
            else:
                for cat_key, kws in DEFAULT_CATEGORIES.items():
                    if last_word == cat_key.lower() or last_word in [kw.lower() for kw in kws]:
                        explicit_category = cat_key
                        clean_merchant = " ".join(words[:-1]).strip() or clean_merchant
                        break
        
        merchant = clean_merchant
        is_income = any(w in merchant.lower() for w in ["gaji", "income", "bonus", "salary", "ekasurya", "dividen", "deposit"])

        if is_income:
            source = "Workplace 1" if "ekasurya" in merchant.lower() else "Workplace 2"
            category_or_source = source
        else:
            category_or_source = explicit_category if explicit_category else resolve_category(merchant)

        entry_id = f"{message.message_id}-{idx}"
        
        # Memory leak prevention: cap pending entries at 100
        if len(PENDING_ENTRIES) > 100:
            PENDING_ENTRIES.pop(next(iter(PENDING_ENTRIES)))
            
        PENDING_ENTRIES[entry_id] = {
            'merchant': merchant,
            'amount': amount,
            'is_income': is_income,
            'category_or_source': category_or_source,
            'now_str': now_str,
            'date_str': date_str
        }

        type_lbl = "📈 Income" if is_income else "📉 Expense"
        lbl_field = "Source" if is_income else "Category"
        
        summary_text = (
            f"❓ <b>Confirm Transaction Entry</b>\n\n"
            f"🏪 <b>Description:</b> <code>{merchant}</code>\n"
            f"💵 <b>Amount:</b> <code>Rp {amount:,.2f}</code>\n"
            f"🏷️ <b>Type:</b> {type_lbl}\n"
            f"📂 <b>{lbl_field}:</b> <code>{category_or_source}</code>\n\n"
            f"<i>Does this look correct? Choose an action below:</i>"
        )

        markup = types.InlineKeyboardMarkup(row_width=2)
        btn_confirm = types.InlineKeyboardButton("✅ Confirm & Submit", callback_data=f"submit_{entry_id}")
        btn_edit = types.InlineKeyboardButton("✏️ Edit Type/Category", callback_data=f"edit_{entry_id}")
        btn_cancel = types.InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{entry_id}")
        markup.add(btn_confirm)
        markup.add(btn_edit, btn_cancel)

        bot.reply_to(message, summary_text, parse_mode="HTML", reply_markup=markup)
        
    if processed_count == 0:
        bot.reply_to(message, "💡 Please provide a numeric amount alongside your description.\nExample: <code>Mcdonalds 120000</code>\nBulk Example: <code>Gepuk 35000 food, Susu 10000 food</code>", parse_mode="HTML")

def main():
    if not TELEGRAM_BOT_TOKEN:
        print("⚠️ CRITICAL: TELEGRAM_BOT_TOKEN is empty in .env configuration.")
        print("Please edit .env, populate your token from BotFather, and re-launch standalone_bot.py.")
        return
        
    print("🚀 Standalone Antigravity Google Sheets Telegram Bot coming online...")
    print(f"Targeting Spreadsheet ID: {SPREADSHEET_ID}")
    
    while True:
        try:
            bot.polling(none_stop=True, interval=0, timeout=20, request_timeout=60)
        except KeyboardInterrupt:
            print("\n🛑 Shutting down Telegram bot gracefully upon user request...")
            break
        except Exception as e:
            print(f"\n⚠️ Network socket timeout/reset caught: {e}")
            print("🔄 Reconnecting in 5 seconds...")
            time.sleep(5)

if __name__ == "__main__":
    main()
