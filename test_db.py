import os
import sys
import psycopg2

def test_db():
    try:
        conn = psycopg2.connect(
            dbname="finance_db",
            user="finance_user",
            password="finance_pass",
            host="localhost",
            port="5432"
        )
        cur = conn.cursor()
        
        # Test transactions
        cur.execute("SELECT t.date, t.merchant, c.name, t.amount, c.type FROM transactions t LEFT JOIN categories c ON t.category_id = c.id ORDER BY t.date DESC LIMIT 5")
        transactions = cur.fetchall()
        print("Transactions:")
        for t in transactions:
            print(t)
            
        cur.close()
        conn.close()
        print("DB connection successful.")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_db()
