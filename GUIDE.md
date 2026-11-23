# Z-Nxt Payslip & Attendance System — Complete Guide

This document explains the current source project and how to run it locally.
For public hosting, use the step-by-step [DEPLOY.md](./DEPLOY.md).

---

## 1. What this app is

A web app (Python + Flask) using local SQLite by default or a configured hosted
MySQL/PostgreSQL database for:
- Employees: fill weekly timesheets, view/download their payslips.
- Admin: manage employees, approve timesheets, run payroll, mark payslips
  as Paid, email payslip PDFs, manage holidays and settings.

Local database and uploaded/generated files are stored under `instance/` by default.
On a hosted service, configure a durable `INSTANCE_DIR` and database.

---

## 2. Two ways to use it

| You want to… | Use this |
|---|---|
| Run the local app | `run-local.bat` on Windows, or `python wsgi.py` |
| Host the app online | Follow [DEPLOY.md](./DEPLOY.md) |
| Change the app | Edit the Python source, templates, and static files |

---

## 3. Folder & file structure

```
Payslip_deploy/
├─ app.py                        <- application, database models, and routes
├─ wsgi.py                       <- production WSGI entry point
├─ serve.py                      <- Waitress production server
├─ run-local.bat                 <- Windows local test launcher
├─ requirements.txt              <- pinned Python dependencies
├─ runtime.txt / Procfile        <- Python runtime and host start command
├─ render.yaml                   <- Render demo blueprint
├─ migrate_data.py               <- one-time local SQLite to hosted SQL migration
├─ mysql/                        <- generated schema and SQL data export
├─ templates/                    <- HTML templates
├─ static/                       <- CSS and other static assets
├─ instance/                     <- local database, uploads, PDFs, and backups
└─ DEPLOY.md                     <- production hosting guide
```

---

## 4. Requirements (for making changes)

- **Python 3.12 or newer** installed. Download from
  <https://www.python.org/downloads/> and tick **“Add Python to PATH”**.
- Install packages with `python -m pip install -r requirements.txt`.

---

## 5. Setup & run for development (also on another laptop)

**Step 1 — Copy the source project** to the laptop.
Copy the whole `Payslip` folder. You may skip these (they get regenerated):
`.venv`, `build`, `dist`, `__pycache__`.
Keep the `instance` folder if you want to carry your data.

**Step 2 — One-time setup.** In PowerShell, run:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**Step 3 — Run locally.** Double-click **`run-local.bat`** or run
`.\.venv\Scripts\python.exe wsgi.py`. Open <http://127.0.0.1:8000>.

---

## 6. How to make common changes

After editing a template or CSS file, refresh the browser. Restart the server
after changing Python code.

### a) Company name / address / PAN / GSTIN
- Name/address default: `app.py` → `COMPANY_NAME`, `COMPANY_ADDRESS` (near the top).
- Better: log in as admin → **Settings** page (address, PAN, GSTIN, logo, email).

### b) Company logo
- Admin → **Settings** → upload logo (PNG/JPG). Shown on site + payslip PDF.

### c) Leave policy (CL / EL) — deterministic ledger
- Amounts per half-yearly cycle: `app.py` → `DEFAULT_CL = 6.0`, `DEFAULT_EL = 3.0`.
- Cycles: **Apr–Sep** and **Oct–Mar** (`cycle_index`). At each new cycle **CL resets
  to 6** (unused lapses) and **EL += 3 and carries forward** (accumulates).
- Balances are **derived** (single source of truth) by `build_leave_ledger()`:
  it walks month-by-month from the employee's first tracked cycle, applies credits,
  and subtracts approved CL/EL. Anything taken beyond the balance automatically
  becomes **LOP (absent)**. `cl_balance` / `el_balance` always equal the current
  month's closing (recomputed via `recompute_leave_balances()` after any change).
- **Opening balances** (`opening_cl` / `opening_el`, editable in Employees → Edit)
  set the balance at the employee's first tracked cycle — raise `opening_el` to
  credit prior service.
- **No-leave employment types:** if `employment_type` is **Trainee / Intern / Probation**
  (see `NO_LEAVE_TYPES` + `emp_leave_policy()` in `app.py`), the employee gets **0 CL/EL**
  everywhere — opening, cycle credits and balances are all forced to 0, so any leave day
  becomes LOP. Change the type to Full-time (and set opening balances) on confirmation to
  start accruing leave.
- Where shown: each **payslip** freezes that month's opening/taken/closing CL & EL;
  the **employee report** shows a per-cycle **Leave Ledger** for verification.
- If balances ever look off, just open the **Admin Dashboard** — it re-syncs every
  employee's balances from the ledger automatically.

### d) Salary components / payroll rules
- Per-employee salary (Basic / HRA / Allowances): admin → **Employees → Edit**.
- Payroll calculation: `app.py` → `calculate_payroll()`.
- “Unmarked day = Present or Absent” and “Allow weekend overtime”:
  admin → **Settings**.

### e) Website text or design
- All pages are in `templates/*.html` (plain HTML + Bootstrap).
- Colors/branding: `static/style.css`.
- On-screen messages: search for `flash(` in `app.py`.

### f) Add a new field to an employee
1. Add a column in the `Employee` model in `app.py`.
2. Add it to `_migrate_add_columns()` (so existing DBs get the column).
3. Add an input in `templates/employee_form.html` and save it in the
   `employee_form()` route in `app.py`.

### g) Email (sending payslips)
- Admin → **Settings** → Sender email + Gmail **App Password**.
- To create an App Password: the Gmail account needs 2-Step Verification ON,
  then visit <https://myaccount.google.com/apppasswords>.
- Payslip emails always go to the employee’s **current** email.

### h) Projects & team assignments
- Admin → **Projects**: add company projects/clients (name, client, status, dates).
- Status options: Not Started, Active, On Hold, Maintenance, Completed, Cancelled
  (edit the list in `app.py` → `PROJECT_STATUSES`).
- Open a project → assign employees (optional role + start date).
- **History is kept**: click **End** to stop an assignment (records the end date and
  moves the person to "Past Members") instead of deleting. The **×** button
  permanently deletes a record (use only for mistakes). This history appears on the
  employee report — useful for background/employment verification after someone leaves.
- An employee can be on many projects; a project can have many employees.
- Stored in the `EmployeeProject` table (`employee_id`, `project_id`, `role`,
  `from_date`, `to_date`, `active`).

### Note on offline use
- Bootstrap CSS/JS are bundled locally in `static/vendor/` (not from the internet),
  so the portable app works fully offline. If you upgrade Bootstrap, replace those
  two files.

### Note on payroll list
- The Payroll page lists **every active employee** (newly added ones show up
  immediately as "Not generated"). Click **Generate / Recalculate** to create their
  payslip for the selected month.

### i) Full employee report (by employee code)
- Admin → **Employees** → type an **Employee Code** in the “Report” box → opens
  the full report (personal, employment, statutory, bank, salary, leave, projects,
  recent payslips). Or click **View** on any row.
- Use the **🖨 Print Report** button to print / save as PDF.

### j) Automatic database backups (local SQLite)
- When running on the **local SQLite** database, the app keeps timestamped copies of
  `instance\payslip.db` in `instance\backups\`.
- **Auto:** one backup on each app start (once/day) and one **before every payroll
  generate**. Old backups auto-prune (keeps the newest ~30).
- **Manual:** admin → **Settings** → *Database Backups* → **Create backup now**;
  you can **download** or **delete** any backup from that table.
- Code: `create_backup()`, `list_backups()`, `prune_backups()`, `auto_daily_backup()`
  in `app.py`; routes `/admin/backup`, `/admin/backup/<name>/download`,
  `/admin/backup/<name>/delete`.
- **Hosted (MySQL via `DATABASE_URL`):** this file-copy backup is for SQLite only — use
  your database/hosting provider's automated backups instead (see `DEPLOY.md`).

### k) Activity Log (audit trail)
- Admin → top nav **Activity**: an immutable log of sensitive actions — who did it,
  what, when, and from which IP.
- Logged actions include: payroll generate, adjustments add/delete, payslip
  paid/unpaid/email, employee create/edit/reset-password, attendance
  approve/reject/edit, settings save, backups create/delete, projects & holidays,
  and auth (login/logout/password change).
- Filter by action type or search text; results are paginated.
- Code: `AuditLog` model + `log_action()` helper in `app.py`; page route
  `/admin/activity`; template `templates/activity_log.html`. The log is
  **append-only** — there is deliberately no edit/delete for entries.

### m) HR letters (offer / appointment / confirmation / experience)
- Admin → **Letters**: generate PDF letters auto-filled from an employee's record;
  Preview, **Generate & Save**, or **Generate & Email** to the employee.
- Types: `trainee_offer`, `offer`, `appointment`, `confirmation`, `experience`
  (see `LETTER_TYPES` in `app.py`). Each saved letter is a `GeneratedLetter` row plus a
  PDF in `instance/letters/`; downloads regenerate the PDF from the saved snapshot if the
  file is missing (important on hosted/ephemeral disks).
- Content builder: `letter_fields()` (auto-fill + editable fields), `render_letter_pdf()`
  (fpdf), `send_letter_email()`; routes under `/admin/letters`.
- Default sign-off: **Settings → Letter signatory** (`letter_signatory_name` /
  `letter_signatory_designation`), editable per letter. To tweak the wording, edit the
  per-type text in `render_letter_pdf()`.

### l) Payroll export (Excel / Bank sheet)
- On the **Payroll** page, next to *Generate / Recalculate*, use:
  - **⬇ Payroll (Excel)** — full register for the month (all components, deductions,
    net pay) as `.xlsx`.
  - **🏦 Bank Transfer Sheet** — a simple sheet (Employee, A/C No., IFSC, Net Pay)
    for uploading to your bank.
- CSV fallback is also supported.
- Requires the `openpyxl` package (already in `requirements.txt`).
- Code: `_payroll_export_rows()`, `_build_xlsx()`, `_build_csv()` and route
  `/admin/payroll/export` in `app.py`.

---

## 7. Deploy this website

For a public website, do not expose the local development server or copy the
project's `instance` folder into a public repository. Follow [DEPLOY.md](./DEPLOY.md)
for the recommended VPS setup, persistent storage, HTTPS, and hosted database
steps.

---

## 8. Logins

- **Local default admin:** Employee Code `ADMIN` / `admin123` (the app requires
  a password change after first login).
- **Production admin:** Employee Code `ADMIN` and the protected
  `INITIAL_ADMIN_PASSWORD` configured during deployment; change it when prompted.
- **Employee:** Employee Code (e.g. `SC20250105`) or email / password.
  New employees get a temporary password and must change it on first login.

---

## 9. Data & backup

- Local SQLite lives in `instance\payslip.db`; hosted SQL data lives in the
  configured `DATABASE_URL`. Uploaded/generated files live under `INSTANCE_DIR`.
- **Automatic backups (local SQLite):** the app snapshots the DB into `instance\backups\`
  on each startup (once/day) and before every payroll run (see §6j). Manage them from
  admin → **Settings** → *Database Backups*. On hosted SQL databases, use the provider's backups.
- **Manual file backup:** copy the whole `instance` folder somewhere safe from time to time.
- **Move to another laptop:** copy the local `instance` folder to the other laptop.
- Payslips store a **snapshot** of the employee’s details at the time they were
  generated, so old payslips keep their old salary/details even if you later
  change the employee — history is preserved automatically.

---

## 10. Access from another device

- On the same Wi-Fi, another device can open `http://YOUR-PC-IP:8000` while
  `wsgi.py` is running. This is only for trusted local-network testing.
- For public internet access, use [DEPLOY.md](./DEPLOY.md). Do not expose the
  local server directly to the public internet.

---

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| Browser doesn’t open | Type `http://127.0.0.1:8000` manually. |
| “Port 8000 in use” | Another copy is already running; close its console window. |
| Email error `535 BadCredentials` | Wrong/expired Gmail App Password, or 2-Step Verification is OFF. Create a new App Password and save it in Settings. |
| Forgot admin password | Use the in-app Forgot Password flow if email is configured; otherwise ask the system maintainer to reset the account safely. Do not delete the database. |

---

*Built for Z-Nxt Consulting Services.*
