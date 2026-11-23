# Z-Nxt Consulting Services — Payslip & Attendance System

A Flask application where employees fill in their attendance, the admin approves
it, salary is calculated, and payslip PDFs are generated. Run it locally for
testing or deploy it to a server. A hosted deployment sends data to that server
and its database; follow [DEPLOY.md](./DEPLOY.md) and review your organization's
privacy, storage, and backup requirements before using real employee data.

---

## How to run it (first time)

Do this once:

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

## To run it daily

Either of these:

- **Easy way:** double-click `run-local.bat`.
- **Or from the command line:**
  ```powershell
  .\.venv\Scripts\python wsgi.py
  ```

Then open in the browser: **http://127.0.0.1:8000**

For step-by-step public hosting instructions, see [DEPLOY.md](./DEPLOY.md).

> You can also open it from a mobile: first find your computer's IP (`ipconfig`),
> run `wsgi.py` (it listens on `0.0.0.0`), and open
> `http://<computer-IP>:8000` in the mobile browser (both must be on the same WiFi).

---

## Login (default admin)

| Role  | Email            | Password  |
|-------|------------------|-----------|
| Admin | admin@znxt.com   | admin123  |

> These credentials are for a new local development database only; first login
> requires a password change. Production uses the one-time `INITIAL_ADMIN_PASSWORD`
> configured during deployment (see [DEPLOY.md](./DEPLOY.md)).

---

## The full flow (how it works)

1. **Admin** creates employees via `Employees > Add Employee` (with salary, email, password).
2. **Employee** logs in and fills Mon–Fri attendance each week under `My Attendance`.
   - Saturday & Sunday are automatically **off (paid)**.
3. **Admin** goes to the `Attendance` page and clicks **Approve**.
   - As soon as CL/EL is approved, the employee's leave balance decreases automatically.
   - When the balance runs out, the leave becomes **Absent (LOP)**.
4. **Admin** chooses a month in `Payroll` and clicks **Generate** → all payslips are created.
5. After making the payment, click **Mark Paid**.
6. The employee can view/download their slip under `My Payslips`. The admin can also export the PDF.

---

## Salary calculation (rules)

- `Gross = Basic + HRA + Allowances`
- `Per day = Gross ÷ (total days in the month)`
- **No deduction:** Present, Saturday/Sunday off, company holidays, approved CL/EL.
- **Deducted:** unapproved Absent (full day) + Half-day (half a day) + any working day not marked at all (LOP).
- `Net = Gross − (Per day × unpaid days)`

Leave: a new employee gets a default of **CL = 6, EL = 3** (per 6-month cycle).
**CL** resets every cycle (April/October) — any unused CL lapses. **EL** carries
forward — any unused EL is added to the next cycle. The admin can change anyone's
opening balance at any time (`Employees > Edit`).

> **Trainee / Intern / Probation:** these employment types get **no paid leave** —
> the system keeps their CL/EL at **0**, so taking leave deducts that day's salary.
> On confirmation, set the Employment Type to *Full-time* and set the Opening CL/EL.

---

## Holidays

Add festival/extra holidays on the `Holidays` page. Those days are not deducted.
(Sat/Sun are already off, so there is no need to add them here.)

---

## Data & Backup

- On local (SQLite) all data is in one file: `instance/payslip.db`; PDFs in `instance/payslips/`.
- **Automatic backup (local SQLite):** the app takes a DB snapshot into `instance/backups/`
  every day at startup and before each payroll generation (keeps the last 30). Manual backup:
  Admin → **Settings** → *Database Backups* → **Create backup now**.
- **On hosted (MySQL):** when `DATABASE_URL` points to a cloud DB, rely on your hosting/DB
  provider's automatic backups in that case (see `DEPLOY.md` / `MYSQL_SETUP.md`).

---

## New features (for the admin)

- **HR Letters** (top nav → *Letters*): Trainee/Employment Offer, Appointment,
  Confirmation and Experience/Relieving letters are auto-filled and generated — you can
  preview, download, or send them directly to the employee's email. The signatory is set in Settings.
- **Activity Log** (top nav → *Activity*): who did what — payslip paid/unpaid,
  salary/attendance changes, logins, backups, etc. — with timestamp + IP.
- **Payroll export** (Payroll page): with one click, download the whole month's **Excel**
  register or a **Bank Transfer Sheet** (Name, A/C, IFSC, Net Pay).
- **Email:** as soon as it is marked "Paid", the payslip PDF goes to the employee's email
  (requires a Gmail App Password).
- You can add the company/payslip logo from Settings.

> **Security:** the first time you log in, change the admin's default password (`admin123`) immediately.
