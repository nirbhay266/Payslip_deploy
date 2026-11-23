# Z-Nxt Payslip — MySQL Setup (Step by Step)

This document has the full detail:
1. What all to set up in MySQL
2. Which tables are created and which columns each table has
3. How history (past months' data) is stored
4. How to load data — the **automatic way** (recommended) **and** the raw `INSERT` command way

For a complete server deployment walkthrough, see [DEPLOY.md](./DEPLOY.md).

> Ready-made SQL files are also generated:
> - `mysql/schema_mysql.sql` — `CREATE TABLE` for all tables
> - `mysql/data_mysql.sql` — `INSERT` for your current data (including history)
>
> `mysql/data_mysql.sql` contains sensitive employee/payroll data. Do not commit,
> email, or publicly upload it. The Git ignore rules exclude it.
>
> To regenerate both: `python export_mysql_sql.py`

---

## 0) Understand the big picture

- The app **itself** creates the tables in MySQL when you run it with `DATABASE_URL` set
  (`init_db()` -> `db.create_all()`). That means **in normal use you do not need to
  create tables by hand**.
- You are left with two tasks:
  1. Create an **empty MySQL database** (and its connection URL).
  2. Load the **existing data** into that database once (via the migration script, or a SQL file).
- After that, **all new data is INSERTed by the app itself** (add employee, timesheet,
  generate payslip, payment) — you will not need to write `INSERT` manually.

---

## 1) Create the MySQL database

### Option A — Hosted managed MySQL
1. Choose a managed MySQL provider and create a service/database. Providers,
   plan availability, and pricing change; check current storage, backup, and
   network-access limits before choosing a plan.
2. Open the service's connection information. It should provide:
   - `Host` (e.g. `mysql-znxt-xxxx.aivencloud.com`)
   - `Port` (e.g. `12345`)
   - `User` (e.g. `avnadmin`)
   - `Password`
   - `Database name` (e.g. `defaultdb`)
3. Build your `DATABASE_URL` from these:
   ```
   mysql://USER:PASSWORD@HOST:PORT/DBNAME
   ```
   Example:
   ```
   mysql://avnadmin:AVNS_abc123@mysql-znxt-xxxx.aivencloud.com:12345/defaultdb
   ```

### Option B — Local MySQL (to test on your own PC)
1. Install MySQL Server + **MySQL Workbench**.
2. Connect in Workbench and create a database:
   ```sql
   CREATE DATABASE znxt_payslip CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```
   > `utf8mb4` so that names/addresses/emoji are all stored safely.
3. The `DATABASE_URL` will be:
   ```
   mysql://root:YOUR_PASSWORD@127.0.0.1:3306/znxt_payslip
   ```

> Some providers create a default database for you; others ask you to create one.
> Follow the provider's instructions for database name, TLS, and network access.

---

## 2) Tables and their columns (7 tables)

The app creates these tables itself via `db.create_all()`. The exact `CREATE TABLE` is in
`mysql/schema_mysql.sql`. Below is the meaning of each table:

> **Note:** besides these 7 core tables, the app also creates a few more tables
> **automatically** — `generated_letter` (history of HR letters), `education` (qualifications),
> `payroll_adjustment` (a month's bonus/allowance), and `audit_log` (a record of who did
> what). You do not need to do anything for these — `db.create_all()` creates them all.
> That is why **Method A (migrate_data.py)** is the safest for migration.

### 2.1 `employee` — each employee's master record (current data)
| Column | Type | Meaning |
|---|---|---|
| `id` | INT PK auto | internal id |
| `emp_code` | VARCHAR(30) UNIQUE | Employee Code (login id), e.g. `SS20230611` |
| `name`, `email` | VARCHAR | name, email (email UNIQUE) |
| `password_hash` | VARCHAR(255) | hashed password (never plain) |
| `role` | VARCHAR(20) | `admin` or `employee` |
| `department`, `designation`, `joining_date` | | job info |
| `father_name`, `mother_name`, `dob`, `gender`, `marital_status`, `blood_group` | | personal |
| `personal_phone`, `personal_email`, `address`, `permanent_address` | | contact |
| `emergency_name`, `emergency_phone` | | emergency contact |
| `pan`, `aadhaar`, `uan`, `pf_number`, `esi_number` | | statutory IDs |
| `employment_type`, `work_location`, `reporting_manager` | | employment |
| `basic`, `hra`, `allowances` | FLOAT | **current** salary components |
| `bank_name`, `bank_account`, `ifsc` | | bank |
| `cl_balance`, `el_balance` | FLOAT | current leave balance (derived from the ledger) |
| `last_leave_cycle`, `opening_cl`, `opening_el` | | leave cycle tracking |
| `resignation_date` | DATE | last working day (inactive as soon as set) |
| `active` | BOOL | 1 = active, 0 = left |
| `must_change_password` | BOOL | 1 = must change password on first login |

> **Note:** `basic/hra/allowances` here are the **current** values. Past months' salary
> is not here — it is frozen in the snapshot inside each payslip (see point 3 below).

### 2.2 `attendance` — day-by-day timesheet (this is the daily history)
| Column | Type | Meaning |
|---|---|---|
| `id` | INT PK | |
| `employee_id` | INT FK→employee.id | which employee |
| `date` | DATE | which day |
| `status` | VARCHAR(20) | `present` / `wfh` / `half` / `cl` / `el` / `absent` / `overtime` |
| `hours` | FLOAT | how many hours worked that day |
| `note` | VARCHAR(255) | work description |
| `approved` | BOOL | whether the admin approved it |
| `filled_at` | DATETIME | when it was filled |
| UNIQUE(`employee_id`,`date`) | | one record per day |

> One row per day — it is never replaced, so the **entire attendance history**
> always stays safe here.

### 2.3 `payslip` — each month's salary slip + its frozen snapshot
| Column | Type | Meaning |
|---|---|---|
| `id` | INT PK | |
| `employee_id` | INT FK | |
| `month`, `year` | INT | which month's slip |
| `gross`, `per_day`, `present_days`, `paid_leave_days`, `weekoff_days`, `holiday_days`, `absent_days`, `half_days`, `deduction`, `net` | FLOAT | calculated figures |
| `status` | VARCHAR(20) | `generated` or `paid` |
| `generated_at`, `paid_at`, `emailed_at` | DATETIME | timestamps |
| `payment_ref`, `payment_mode`, `payment_proof` | | UTR / mode / screenshot filename |
| `details_json` | TEXT | **full snapshot** (see point 3) |
| UNIQUE(`employee_id`,`month`,`year`) | | one slip per month |

### 2.4 `project` — the company's projects
| Column | Meaning |
|---|---|
| `id` | PK |
| `name`, `client`, `description` | project info |
| `status` | `active` / `on-hold` / `completed` |
| `start_date`, `end_date`, `created_at` | dates |

### 2.5 `employee_project` — which employee is on which project (assignment history)
| Column | Meaning |
|---|---|
| `id` | PK |
| `employee_id` FK, `project_id` FK | link |
| `role` | role on the project |
| `from_date`, `to_date` | from when to when |
| `active` | 1 = currently running, 0 = past |

> When an employee leaves a project, that row's `active=0` + `to_date` is set — the record
> is not deleted, so the **"worked from when to when" history** is preserved.

### 2.6 `holiday` — company holidays
| Column | Meaning |
|---|---|
| `id` PK, `date` UNIQUE, `name` | the holiday's date and name |

### 2.7 `setting` — company/email settings (key-value)
| Column | Meaning |
|---|---|
| `key` PK, `value` | e.g. `sender_email`, `smtp_host`, `company_address`, `auto_email` etc. |

---

## 3) How history is maintained (most important)

Your requirement: "a past month's payslip must not change, even if the employee's
salary/address changes today." This is guaranteed in 3 ways:

1. **Attendance (daily history):** `attendance` has a separate row for each day. Nothing is
   overwritten — the full record is preserved.

2. **Payslip snapshot (`details_json`):** when a month's payslip is created, the data at that
   time is **frozen entirely into JSON**. This contains:
   - that month's salary (`snapshot.basic/hra/allowances`)
   - the employee's name/emp_code/PAN/address at that time (`snapshot`)
   - the company details at that time (`company`)
   - the day-by-day breakdown (`day_rows`)
   - the leave open/close CL & EL (`leave`)

   Example (one payslip's `details_json`, shortened):
   ```json
   {
  "gross": 25000,
  "per_day": 833.33,
  "present_days": 22,
  "weekoff_days": 8,
  "net": 25000.0,
  "snapshot": {
    "name": "Santosh Kr Singh",
    "emp_code": "SS20230611",
    "basic": 12500,
    "hra": 5000,
    "allowances": 7500,
    "address": "Kolkata",
    "joining_date": "2023-06-11"
  },
  "company": {
    "name": "Z-Nxt Consulting Services",
    "address": "H. No: 78/A2, ... Bokaro, Jharkhand -827010"
  },
  "leave": {
    "cycle_label": "Oct 2025 - Mar 2026",
    "open_cl": 3.0,
    "cl_added": 3.0,
    "cl_taken": 0.0,
    "close_cl": 6.0,
    "open_el": 6.0,
    "el_added": 6.0,
    "el_taken": 0.0,
    "close_el": 12.0
  }
}
   ```
   So even if `employee.basic` becomes 25000 today, the April 2025 slip still shows 12500.

3. **Project history (`employee_project`):** an assignment is never deleted, only
   `active=0` + `to_date` is set.

---

## 4) The 2 ways to LOAD data

### Method A — Automatic script (only for an approved destination)
This copies database records from your local SQLite into the destination
database — creating tables and inserting records. It does not copy uploaded
files, photos, generated PDFs, or logos. **Only use this for a database approved
and controlled by your organization for this payroll data. Do not use it to
copy real employee/payroll data to a free public demo or an unapproved database.**
The script replaces destination table data; run it deliberately against the
intended database only:
```powershell
cd Payslip_deploy
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:DATABASE_URL="mysql://USER:PASS@HOST:PORT/DBNAME"
.venv\Scripts\python migrate_data.py
```
This transfers employees, attendance, payslips (including history), projects,
and settings.

### Method B — From SQL files (MySQL Workbench / phpMyAdmin)
If you want to run the SQL yourself:
1. **Create the schema:** run the full content of `mysql/schema_mysql.sql` in Workbench.
   (This runs `CREATE TABLE` for the 7 tables.)
2. **Load the data:** run the content of `mysql/data_mysql.sql`.
   (This runs `INSERT` — 6 employees, ~1081 attendance rows, 50 payslips, etc.)

   It can also be done from the command line:
   ```bash
   mysql -h HOST -P PORT -u USER -p DBNAME < mysql/schema_mysql.sql
   mysql -h HOST -P PORT -u USER -p DBNAME < mysql/data_mysql.sql
   ```

> Do **only one** of the two. Method A and B give the same result.

---

## 5) Manual INSERT format (if you must write it yourself)

Normally the app does the INSERTs itself. But if you ever need to add a row by hand, the
format looks like this (these are the real rows in `mysql/data_mysql.sql`):

**One employee:**
```sql
INSERT INTO `employee`
  (`emp_code`, `name`, `email`, `password_hash`, `role`,
   `designation`, `joining_date`, `basic`, `hra`, `allowances`,
   `opening_cl`, `opening_el`, `active`, `must_change_password`)
VALUES
  ('SC20250105', 'Sumit Choudhary', 'sk6302727@gmail.com',
   'scrypt:...(hashed)...', 'employee',
   'SQL Developer', '2025-01-05', 8000, 3200, 4800,
   3, 6, 1, 0);
```
> `password_hash` is never a plain password — the app generates the hash. If you need to
> create one manually, instead create the employee from the app or use "Reset & Email Password".

**One attendance day:**
```sql
INSERT INTO `attendance`
  (`employee_id`, `date`, `status`, `hours`, `note`, `approved`, `filled_at`)
VALUES
  (4, '2025-04-01', 'present', 8, 'SQL development', 1, '2025-04-01 10:00:00');
```

**One payslip (with the history snapshot):**
```sql
INSERT INTO `payslip`
  (`employee_id`, `month`, `year`, `gross`, `per_day`, `present_days`,
   `weekoff_days`, `deduction`, `net`, `status`, `generated_at`, `details_json`)
VALUES
  (2, 4, 2025, 25000, 833.33, 22, 8, 0, 25000, 'paid',
   '2025-04-30 18:00:00',
   '{"gross":25000,"net":25000.0,"snapshot":{"name":"Santosh Kr Singh","basic":12500,"hra":5000,"allowances":7500},"company":{"name":"Z-Nxt Consulting Services"},"leave":{"open_cl":3,"close_cl":3,"open_el":6,"close_el":6}}');
```

> **Important:** in MySQL, write a single-quote `'` as `\'` and a backslash `\` as `\\`.
> This escaping is already done correctly in `data_mysql.sql`.

---

## 6) Everything OK? — queries to check

```sql
SELECT emp_code, name, active, basic, hra, allowances FROM employee;
SELECT COUNT(*) FROM attendance;                 -- ~1081
SELECT COUNT(*) FROM payslip;                     -- 50
SELECT emp_code, month, year, net, status
  FROM payslip JOIN employee ON employee.id = payslip.employee_id
 ORDER BY year, month;
```

---

## 7) After this (day-to-day work)

- New employee, timesheet, payslip, payment — everything happens **through the app**; the app
  INSERTs/UPDATEs into MySQL itself. You do not need to write any SQL again.
- If you need to change old data (history correction), do it from the app's Admin panel too,
  or in an emergency by regenerating `mysql/data_mysql.sql` (`python export_mysql_sql.py`).

---

## Quick reference — what each file does

| File | Purpose |
|---|---|
| `mysql/schema_mysql.sql` | CREATE TABLE for the 7 tables (MySQL) |
| `mysql/data_mysql.sql` | INSERT for the current data (including history) |
| `export_mysql_sql.py` | regenerates both files above |
| `migrate_data.py` | SQLite → MySQL automatic copy (recommended) |
| `DEPLOY.md` | guide for online hosting (VPS or managed app platform + SQL database) |
