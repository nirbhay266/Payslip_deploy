"""
WSGI entry-point for production hosting (Render / Railway / gunicorn / waitress).

- Initialises the database on startup (creates tables + default admin on first run,
  and runs the lightweight column migrations).
- Exposes `app` for the WSGI server:   gunicorn wsgi:app

Local run (optional):  python wsgi.py   -> serves on PORT (default 8000).
"""
import os

from app import app, init_db

# Ensure DB/tables/admin exist before the first request is served.
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    # Cross-platform production server (works on Windows too).
    from waitress import serve
    print(f"Serving Z-Nxt Payslip — open it at http://127.0.0.1:{port}")
    print("(binding on 0.0.0.0 so other devices on your network can reach it too)")
    serve(app, host="0.0.0.0", port=port, threads=8)
