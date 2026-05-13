import os
import json
import psycopg2
from decimal import Decimal
from datetime import date
from dotenv import load_dotenv

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# If modifying these scopes, delete the file token.json.
SCOPES = ['https://www.googleapis.com/auth/spreadsheets']

load_dotenv()

DB_USER = os.getenv("POSTGRES_USER", "finance_user")
DB_PASS = os.getenv("POSTGRES_PASSWORD", "finance_pass")
DB_NAME = os.getenv("POSTGRES_DB", "finance_db")
DB_HOST = os.getenv("POSTGRES_SERVER", "localhost")
DB_PORT = os.getenv("POSTGRES_PORT", "5432")

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")

def fetch_data():
    from datetime import datetime
    try:
        conn = psycopg2.connect(
            user=DB_USER, password=DB_PASS, database=DB_NAME, host=DB_HOST, port=DB_PORT
        )
        cur = conn.cursor()
        
        # Fetch categories
        cur.execute("SELECT id, name, type FROM categories")
        categories = cur.fetchall()
        cat_map = {c[0]: {'name': c[1], 'type': c[2]} for c in categories}
        
        # Fetch transactions
        cur.execute("""
            SELECT t.id, t.date, t.merchant, t.amount, t.category_id, c.name as category_name
            FROM transactions t
            LEFT JOIN categories c ON t.category_id = c.id
            ORDER BY t.date ASC, t.created_at ASC
        """)
        transactions = cur.fetchall()
        
        cur.close()
        conn.close()
    except psycopg2.OperationalError as e:
        print("WARNING: Could not connect to PostgreSQL database (Connection refused).")
        print("Falling back to the default High-Fidelity Frontend Mockup Data to generate the Google Sheet mirroring the frontend...")
        
        cat_map = {
            "cat-1": {"name": "Food & Dining", "type": "expense"},
            "cat-2": {"name": "Transportation", "type": "expense"},
            "cat-3": {"name": "Salary", "type": "income"},
            "cat-4": {"name": "Subscriptions", "type": "expense"},
        }
        
        transactions = [
            ("tx-1", date(2026, 5, 10), "STARBUCKS COFFEE", Decimal('-150000.00'), "cat-1", "Food & Dining"),
            ("tx-2", date(2026, 5, 1), "PT EKASURYA - PAYROLL", Decimal('25000000.00'), "cat-3", "Salary"),
        ]

    income_rows = []
    expense_rows = []
    
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
    
    for tx in transactions:
        tx_id, tx_date, merchant, amount, cat_id, cat_name_db = tx
        cat = cat_map.get(str(cat_id) if cat_id else None, {})
        
        is_income = amount > 0 or cat.get('type') == 'income' or str(cat_id) == 'cat-3'
        date_str = tx_date.strftime("%m/%d/%Y") if isinstance(tx_date, date) else str(tx_date)
        cat_name = cat.get('name', 'General')
        
        if is_income:
            # State income source as "Workplace 1" if it is from Ekasurya, otherwise "Workplace 2"
            if "ekasurya" in merchant.lower() or "ekasurya" in cat_name.lower():
                income_source = "Workplace 1"
            else:
                income_source = "Workplace 2"
            # Income Tab: ['Timestamp', 'Date', 'Income Source', 'Description/Invoice No.', 'Income Amount']
            income_rows.append([now_str, date_str, income_source, merchant, float(abs(amount))])
        else:
            # Expenses Tab: ['Timestamp', 'Purchase Date', 'Item', 'Amount', 'Category']
            expense_rows.append([now_str, date_str, merchant, float(abs(amount)), cat_name])
            
    return {
        'income_rows': income_rows,
        'expense_rows': expense_rows
    }

def get_credentials():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            secret_file = 'credentials.json'
            if not os.path.exists(secret_file):
                # Search for client_secret_*.json
                for f in os.listdir('.'):
                    if f.startswith('client_secret_') and f.endswith('.json'):
                        secret_file = f
                        break
            if not os.path.exists(secret_file):
                print("ERROR: OAuth client secret file not found.")
                print("Please place credentials.json or client_secret_*.json in this directory.")
                return None
            flow = InstalledAppFlow.from_client_secrets_file(secret_file, SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return creds

def create_or_update_sheet(service, data):
    global SPREADSHEET_ID
    
    if SPREADSHEET_ID == "paste_your_existing_spreadsheet_id_here":
        print("ERROR: SPREADSHEET_ID in .env is still set to the placeholder.")
        print("Please edit .env and paste your actual Google Sheets Spreadsheet ID if you want to update an existing sheet.")
        print("Alternatively, remove the SPREADSHEET_ID line from .env to generate a brand new Spreadsheet.")
        return

    if not SPREADSHEET_ID:
        spreadsheet = {
            'properties': {'title': 'Antigravity Tracker (Template Style)', 'locale': 'id_ID'},
            'sheets': [
                {'properties': {'title': 'Income'}},
                {'properties': {'title': 'Expenses'}}
            ]
        }
        spreadsheet = service.spreadsheets().create(body=spreadsheet, fields='spreadsheetId').execute()
        SPREADSHEET_ID = spreadsheet.get('spreadsheetId')
        print(f"Created new Spreadsheet! ID: {SPREADSHEET_ID}")
        with open('.env', 'a') as f:
            f.write(f"\nSPREADSHEET_ID={SPREADSHEET_ID}\n")
    else:
        print(f"Updating existing Spreadsheet ID: {SPREADSHEET_ID}")
        
    try:
        # Fetch full grid data to safely rewrite USD currency formatting to IDR across all sheets
        print("Fetching spreadsheet metadata and cell formatting...")
        meta = service.spreadsheets().get(spreadsheetId=SPREADSHEET_ID, includeGridData=True).execute()
        existing_sheets = {s['properties']['title']: s['properties']['sheetId'] for s in meta['sheets']}
        
        requests = []
        if 'Income' not in existing_sheets:
            requests.append({"addSheet": {"properties": {"title": "Income"}}})
        if 'Expenses' not in existing_sheets:
            requests.append({"addSheet": {"properties": {"title": "Expenses"}}})
            
        if requests:
            res = service.spreadsheets().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={'requests': requests}).execute()
            for repl in res.get('replies', []):
                if 'addSheet' in repl:
                    props = repl['addSheet']['properties']
                    existing_sheets[props['title']] = props['sheetId']
                    
        requests_fmt = []
        
        # Scan every sheet's cells for USD patterns to convert to IDR without breaking surrounding text/dates/formulas
        print("Scanning all tabs to automatically convert USD formats to IDR...")
        for sheet in meta['sheets']:
            sheet_id = sheet['properties']['sheetId']
            for r_idx, row_data in enumerate(sheet.get('data', [{}])[0].get('rowData', [])):
                for c_idx, cell in enumerate(row_data.get('values', [])):
                    user_fmt = cell.get('userEnteredFormat', {})
                    num_fmt = user_fmt.get('numberFormat', {})
                    pattern = num_fmt.get('pattern', '')
                    
                    # Check if it's formatted as USD or contains "$"
                    if num_fmt.get('type') == 'CURRENCY' or '$' in pattern:
                        new_pattern = pattern.replace('[$$-409]', '[$Rp-421]').replace('$', 'Rp')
                        if not new_pattern or new_pattern == pattern:
                            new_pattern = '[$Rp-421] #,##0.00'
                            
                        requests_fmt.append({
                            "repeatCell": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "startRowIndex": r_idx,
                                    "endRowIndex": r_idx + 1,
                                    "startColumnIndex": c_idx,
                                    "endColumnIndex": c_idx + 1
                                },
                                "cell": {
                                    "userEnteredFormat": {
                                        "numberFormat": {
                                            "type": "CURRENCY" if num_fmt.get('type') == 'CURRENCY' else "NUMBER",
                                            "pattern": new_pattern
                                        }
                                    }
                                },
                                "fields": "userEnteredFormat.numberFormat"
                            }
                        })
                        
        # Also ensure our target input amount columns are styled cleanly in IDR
        inc_sheet_id = existing_sheets['Income']
        exp_sheet_id = existing_sheets['Expenses']
        requests_fmt.extend([
            {
                "repeatCell": {
                    "range": {"sheetId": inc_sheet_id, "startRowIndex": 1, "endRowIndex": 1000, "startColumnIndex": 4, "endColumnIndex": 5},
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "CURRENCY", "pattern": "[$Rp-421] #,##0.00"}
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat"
                }
            },
            {
                "repeatCell": {
                    "range": {"sheetId": exp_sheet_id, "startRowIndex": 1, "endRowIndex": 1000, "startColumnIndex": 3, "endColumnIndex": 4},
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "CURRENCY", "pattern": "[$Rp-421] #,##0.00"}
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat"
                }
            }
        ])
        
        if requests_fmt:
            service.spreadsheets().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={'requests': requests_fmt}).execute()
            
        # Define headers
        inc_header = ['Timestamp', 'Date', 'Income Source', 'Description/Invoice No.', 'Income Amount']
        exp_header = ['Timestamp', 'Purchase Date', 'Item', 'Amount', 'Category']
        
        # Ensure Header row 1 is populated
        service.spreadsheets().values().update(
            spreadsheetId=SPREADSHEET_ID, range='Income!A1:E1',
            valueInputOption='USER_ENTERED', body={'values': [inc_header]}).execute()
            
        service.spreadsheets().values().update(
            spreadsheetId=SPREADSHEET_ID, range='Expenses!A1:E1',
            valueInputOption='USER_ENTERED', body={'values': [exp_header]}).execute()
            
        # Fetch existing data from sheets to prevent overwriting manual user changes and avoid appending duplicates
        existing_income = service.spreadsheets().values().get(spreadsheetId=SPREADSHEET_ID, range='Income!A2:E').execute().get('values', [])
        existing_expenses = service.spreadsheets().values().get(spreadsheetId=SPREADSHEET_ID, range='Expenses!A2:E').execute().get('values', [])
        
        # Deduplicate income rows
        inc_seen = set()
        for row in existing_income:
            if len(row) > 3:
                inc_seen.add(str(row[3]).strip().lower())
                
        new_inc = []
        for row in data['income_rows']:
            desc = str(row[3]).strip().lower()
            if desc not in inc_seen:
                new_inc.append(row)
                inc_seen.add(desc)
                
        # Deduplicate expense rows
        exp_seen = set()
        for row in existing_expenses:
            if len(row) > 2:
                exp_seen.add(str(row[2]).strip().lower())
                
        new_exp = []
        for row in data['expense_rows']:
            desc = str(row[2]).strip().lower()
            if desc not in exp_seen:
                new_exp.append(row)
                exp_seen.add(desc)
                
        # Append only new income rows
        if new_inc:
            service.spreadsheets().values().append(
                spreadsheetId=SPREADSHEET_ID, range='Income!A2',
                valueInputOption='USER_ENTERED', insertDataOption='INSERT_ROWS',
                body={'values': new_inc}).execute()
                
        # Append only new expense rows
        if new_exp:
            service.spreadsheets().values().append(
                spreadsheetId=SPREADSHEET_ID, range='Expenses!A2',
                valueInputOption='USER_ENTERED', insertDataOption='INSERT_ROWS',
                body={'values': new_exp}).execute()
                
        print(f"Successfully synced data and converted all USD formats to IDR across all tabs!")
        print(f"URL: https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit")

    except HttpError as err:
        if hasattr(err, 'resp') and err.resp.status in [400, 403, 404]:
            print("\n" + "="*80)
            print("CRITICAL PERMISSION ERROR: Cannot write to the specified Google Sheet.")
            print("="*80)
            print(f"It appears SPREADSHEET_ID is set to a view-only template or inaccessible sheet:")
            print(f"ID: {SPREADSHEET_ID}")
            print("\nTO FIX THIS:")
            print("1. Open the template link in your browser: https://docs.google.com/spreadsheets/d/1Ou3eNm3aVXKWZZiM3RCDloPUZ7z09lKYnIeRocbjY7M/edit")
            print("2. Click 'File' -> 'Make a copy' to duplicate the full document into your own Google Drive.")
            print("3. Copy the NEW Spreadsheet ID from your duplicated document's URL bar.")
            print("4. Replace the SPREADSHEET_ID value in your '.env' file with your new copied ID.")
            print("5. Run this sync script again.")
            print("="*80 + "\n")
        else:
            print(f"Google Sheets API Error: {err}")

def main():
    print("Extracting data from PostgreSQL...")
    data = fetch_data()
    print(f"Extracted {len(data['income_rows'])} income rows and {len(data['expense_rows'])} expense rows.")
    
    print("Authenticating with Google Sheets...")
    creds = get_credentials()
    if not creds:
        return
        
    service = build('sheets', 'v4', credentials=creds)
    create_or_update_sheet(service, data)

if __name__ == '__main__':
    main()
