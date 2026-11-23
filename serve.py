"""
Production server for the Z-Nxt Payslip System (using waitress).

For local development use `python app.py` (debug).
For deployment / real use run this file:  python serve.py
It serves on 0.0.0.0:5000 so a Cloudflare Tunnel can expose it.
"""
import os

from waitress import serve

from app import app, init_db

if __name__ == "__main__":
    # Get the database ready (tables + migrations + default admin/settings)
    init_db()

    port = int(os.environ.get("PORT", "5000"))
    print("=" * 60)
    print("  Z-Nxt Payslip System - PRODUCTION server")
    print(f"  Local:  http://127.0.0.1:{port}")
    print("  (Cloudflare Tunnel will expose this via a public link)")
    print("=" * 60)
    # threads: enough for a small company
    serve(app, host="0.0.0.0", port=port, threads=8)
