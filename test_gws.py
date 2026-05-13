import subprocess
import json

def test_gws():
    payload = {
        "properties": {
            "title": "Antigravity Finance Dashboard"
        }
    }
    try:
        result = subprocess.run(
            ['gws', 'sheets', 'spreadsheets', 'create', '--json', json.dumps(payload)],
            capture_output=True,
            text=True,
            check=True,
            shell=True
        )
        print("Success:", result.stdout)
    except subprocess.CalledProcessError as e:
        print("Error out:", e.stdout)
        print("Error err:", e.stderr)

if __name__ == "__main__":
    test_gws()
