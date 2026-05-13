import os
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

def main():
    creds = Credentials.from_authorized_user_file('token.json', ['https://www.googleapis.com/auth/spreadsheets'])
    service = build('sheets', 'v4', credentials=creds)
    from dotenv import load_dotenv
    load_dotenv()
    sheet_id = os.getenv("SPREADSHEET_ID", "1Ou3eNm3aVXKWZZiM3RCDloPUZ7z09lKYnIeRocbjY7M")
    
    meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    print("Target Spreadsheet Title:", meta['properties']['title'])
    for sheet in meta['sheets']:
        props = sheet['properties']
        print(f"Sheet: {props['title']} (ID: {props['sheetId']})")

if __name__ == '__main__':
    main()
