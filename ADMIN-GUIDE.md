# Z‑Nxt Payslip & Attendance — Admin Operations Manual

A plain‑language, day‑to‑day guide for the **Admin** who runs payroll. It covers the
normal monthly routine, every screen, and the newer features (activity log, database
backups, payroll export).

> Related docs:
> - **README.md** — how to install and start the app.
> - **GUIDE.md** — technical guide (project layout and local operation).
> - **DATA-EDITING-GUIDE.md** — exact step‑by‑step for editing any data (current or history).
> - **DEPLOY.md / MYSQL_SETUP.md** — hosting this app online with a SQL database.
>
> This manual focuses on **operating** the system. When an edit gets tricky, follow
> the DATA-EDITING-GUIDE.

---

## 1. Logging in

1. Open the app in your browser (locally **http://127.0.0.1:8000**, or your hosted URL).
2. Log in with **Employee Code or Email** + password.
3. Admin top menu: **Dashboard · Employees · Timesheets · Payroll · Projects · Holidays · Activity · Settings**.

> **Local default admin login:** Employee Code **`ADMIN`** with password **`admin123`**.
> On production, use the one-time password configured as `INITIAL_ADMIN_PASSWORD`
> during deployment. A newly created admin account is required to change its password
> after first login. See [DEPLOY.md](./DEPLOY.md) before hosting this app publicly.

---

## 2. The monthly routine (the short version)

Do this each month, in order:

1. **Employees fill timesheets** (Mon–Fri) throughout the month. Sat/Sun are auto‑off (paid).
2. **You approve timesheets** → **Timesheets** page → *Approve* (or fix, then approve).
3. **Add any bonus/allowance** for the month → **Payroll** → row → *+ Bonus/Allowance*.
4. **Generate payslips** → **Payroll** → pick the month → *Generate / Recalculate Payslips*.
5. **Check** each payslip (View / PDF). Fix and recalculate if needed.
6. **Pay salaries**, then **Mark Paid** on each row (set the real payment date).
7. **Send payslips** → *Email* (or auto‑email on Paid if enabled in Settings).
8. **Export** the register / bank sheet if your accountant or bank needs it (§8).

> **Golden rules**
> - A **Paid** payslip is locked. To change it: **Unmark Paid → edit → Recalculate → Mark Paid**.
> - You **cannot generate a future month** — wait until the month has started and
>   timesheets are filled.
> - After changing salary, attendance, holidays, or settings, **Recalculate** the month.

---

## 3. Dashboard

Top menu → **Dashboard**. Quick snapshot of the company: employee counts, leave policy
(**CL = 6, EL = 3** per half‑year), pending timesheets, and recent activity. Opening the
dashboard also **re‑syncs every employee's leave balance** from their attendance ledger,
so it's a good "reset" if a balance ever looks off.

---

## 4. Employees

Top menu → **Employees**. Add people, edit details, view full reports.

- **Add Employee** → fill the form → Save. Leave *Employee Code* blank to auto‑generate;
  leave *password* blank to auto‑create a temporary one (emailed; they change it on first login).
- **Edit** (per row) → change identity, salary (Basic/HRA/Allowances), bank, statutory IDs,
  opening leave balances, resignation date, photo. Save.
- **View** (per row, or type an Employee Code in the *Report* box) → the full employee
  report (personal, job, statutory, bank, salary, leave ledger, projects, recent payslips).
  Use **🖨 Print Report** to save as PDF.
- **Reset Password** (from View) → generates a new temporary password (emailed).
- **Timesheet** (per row) → admin override to edit **any** week for that person, past or future (§5).

> Full details and edge cases: **DATA-EDITING-GUIDE.md §2, §3**.

---

## 5. Attendance & timesheets

Attendance is what drives deductions. Two ways in:

- **Approve what employees submit:** Top menu → **Employees → Timesheets & Approvals**. Review
  pending days (you can change status/hours/note inline), then **Approve** or **Reject**.
- **Edit a whole month directly (incl. past months & already‑approved days):** open the
  employee (**Employees → All Employees →** a name, or the **Timesheet** button on the list) →
  **Edit Timesheet**. Pick the **month** (Prev/Next month or the month/year jump), set each
  day's Type/Hours/Note, and **Save**. Entries here are **approved immediately**, the CL/EL
  balance is **recomputed automatically**, and that month's unpaid payslip is **refreshed on
  save**. Clearing a day's Type and saving **removes** that day.

**Day statuses and pay:**

| Status | Effect on pay |
|---|---|
| Present / WFH | Full paid day |
| CL / EL | Paid **if** balance available; surplus becomes **LOP (absent)** and is deducted |
| Half Day | Half day deducted |
| Absent | Full day deducted |
| Overtime | Weekend/extra work (only if "Allow weekend work" is on in Settings) |

> After editing a past week, go to **Payroll** and **Recalculate** that month (unmark Paid first
> if needed). Non‑paid payslips for edited months also auto‑refresh on save.

---

## 6. Leave policy (CL / EL)

- New employees start with **CL = 6** and **EL = 3** per half‑yearly cycle.
- **Cycles:** **Apr–Sep** and **Oct–Mar**. On **1 April** and **1 October**:
  - **CL resets to 6** (unused CL lapses — does *not* carry over).
  - **EL adds 3 and carries forward** (unused EL accumulates).
- Balances are **derived automatically** from approved attendance — you don't type the
  live balance. To credit prior service or set a starting point, edit **Opening CL / Opening EL**
  (Employees → Edit).
- **Trainees / Interns / Probation get NO paid leave.** If an employee's **Employment Type**
  (Employees → Edit) is *Trainee*, *Intern*, or *Probation*, their CL and EL stay **0** — the
  system forces it automatically. Any CL/EL day they mark is treated as **unpaid (LOP)** and
  deducted, which matches trainee terms ("no pay for days not reported"). When you later
  change their type to *Full-time* (confirmation), set their **Opening CL/EL** and they begin
  earning leave normally.
- **"Regular employee from" date (trainee → confirmed).** A trainee's *joining date* is their
  training start, when they had **no** paid leave. So when you confirm them as a regular
  employee, also set **Employees → Edit → "Regular employee from"** to the confirmation month.
  CL/EL then start accruing from that month only — **nothing accrues during the training
  period**. If they are confirmed in the middle of a half‑year cycle, that first cycle is
  **pro‑rated** (1 CL + 0.5 EL for each remaining month). *Example:* confirmed in June →
  Jun–Sep is 4 months → **4 CL + 2 EL** for the Apr–Sep cycle. Leave this field **blank** for
  normal direct hires; the system then uses the Joining Date.
- Each payslip freezes that month's **opening / taken / closing** CL & EL. The employee
  report shows a per‑cycle **Leave Ledger** for verification.
- **Paid leave is always capped at the real balance on the payslip itself.** Any CL/EL a
  person marks beyond their available balance (and *all* CL/EL for a trainee, whose balance
  is 0) is deducted as LOP — even if the nightly leave‑normalisation pass hasn't run yet.
  This means a payslip can never accidentally "pay" leave the person didn't have.

> Example: someone who uses all 6 CL in April has 0 CL for May–Sep; further leave that
> half‑year is LOP. On 1 October they get a fresh 6 CL.

### Trainee / Intern payslip looks different (Stipend Slip)

When an employee's **Employment Type** is *Trainee*, *Intern*, or *Probation*, their payslip
is generated in a dedicated **Stipend Slip** format:

- Title reads **"Stipend Slip for the month of …"** (with a small *"Trainee / Intern"* note).
- The **CL / EL leave table is hidden** and replaced by a clear line: *"trainees / interns are
  not entitled to paid leave during the training period; any day not worked is unpaid."*
- Earnings show a single **Stipend** line (not Basic / HRA / Allowances).
- The net figure is labelled **NET STIPEND**.
- The employment type is **frozen into the payslip** at generation, so after the person is
  confirmed to *Full‑time*, their old training‑period slips still print correctly as stipend
  slips, and their new slips print as normal payslips.

---

## 7. Payroll & payslips

Top menu → **Payroll**. Pick **Month + Year** (top‑right).

- **Generate / Recalculate Payslips** — builds payslips for every active employee from
  current attendance + current salary. Creates missing ones, updates *Generated* ones,
  **skips Paid** ones. Future months are blocked.
- **+ Bonus/Allowance** (per row) — add an extra earning (Bonus, Incentive, Arrears, etc.).
  It's added on top of salary and is **not** reduced by LOP. Remove with the × next to it.
- **View / PDF / Email** (per row) — see, download, or email the payslip.
- **Mark Paid** (per row) — enter payment date, mode (NEFT/IMPS/UPI/Cheque/Cash), optional
  Ref/UTR and proof. The **payment date** becomes the payslip's document date.
- **Unmark Paid** — unlocks a Paid payslip back to *Generated* so you can correct it.

---

## 8. Payroll export (Excel & bank sheet) — *new*

On the **Payroll** page, next to *Generate / Recalculate*:

- **⬇ Payroll (Excel)** — the full register for the selected month: every earning,
  deduction, and net pay, as an `.xlsx` file you can hand to your accountant.
- **🏦 Bank Transfer Sheet** — a simple sheet (Employee, A/C No., IFSC, Net Pay) to upload
  to your bank for salary transfers.

Both download instantly for the currently selected Month + Year. (CSV is also available.)

---

## 9. Database backups — *new*

- **Local (SQLite):** the whole system is one file, `instance/payslip.db`. The app snapshots
  it into `instance/backups/` on each startup (once/day) and **before every payroll run**,
  keeping roughly the newest 30. Make one on demand from **Settings → Database Backups**
  (Create / Download / Delete). **Restore:** stop the app, replace `instance/payslip.db`
  with a backup file (rename it to `payslip.db`), restart.
- **Hosted (MySQL via `DATABASE_URL`):** the built‑in file backup does not apply — rely on
  your database/hosting provider's automated backups and point‑in‑time restore instead
  (see `DEPLOY.md` / `MYSQL_SETUP.md`).

> Tip: download a backup before any big change (bulk edits, importing history, upgrades).

---

## 10. Activity log (who did what) — *new*

Top menu → **Activity**. An **append‑only audit trail** of sensitive actions — nobody can
edit or delete entries, which is what makes it trustworthy for your company as it grows.

Each entry records **who** (name + code), **what** (action), **when** (timestamp),
**target** (which employee/payslip/setting), and the **IP** it came from.

Logged actions include:

- **Payroll:** generate, adjustment add/delete.
- **Payslips:** marked paid, unmarked, emailed.
- **Employees:** create, edit, reset password.
- **Attendance:** approve, reject, admin edit.
- **Config:** settings saved, holidays add/delete, projects create/delete.
- **Backups:** create, delete.
- **Auth:** login, logout, password change.

Use the **action filter** and **search box** to narrow down; results are paginated.

> Good for month‑end review, resolving "who changed this salary?" questions, and
> demonstrating internal controls to auditors or clients.

---

## 10b. HR Letters (offer / appointment / etc.) — *new*

Top menu → **Letters**. Generate professional PDF letters that auto‑fill from an
employee's saved details, then download or email them.

**Letter types:**
- **Trainee Offer Letter** — stipend, training period, and *no paid leave* clause.
- **Employment Offer Letter** — salary, benefits, and a salary annexure (with variable pay).
- **Appointment Letter** — formal terms (remuneration, probation, notice, confidentiality).
- **Confirmation Letter** — trainee/probation → confirmed employee.
- **Experience / Relieving Letter** — issued when someone leaves.

**How to create one:**
1. **Letters** page → pick the **employee** and **letter type** → *Create letter*
   (or open an employee → **Generate a letter for this employee**).
2. Every field is **pre‑filled** from the employee's record (name, address, designation,
   salary, joining date, reporting manager). **Review and edit** anything.
3. Choose:
   - **Preview PDF** — opens in a new tab, *not* saved.
   - **Generate & Save** — saves a copy under the employee's letter history.
   - **Generate & Email** — saves *and* emails the PDF to the employee (uses your
     Settings email; same setup as payslip emails).
4. Saved letters appear in the table with **Download**, **Email** and **Delete** actions.

The sign‑off (name + designation) defaults to **Settings → Letter signatory**
(e.g. *Santosh Singh, Manager HR and Admin*) and can be changed per letter. The company
name, address, PAN and logo come from your company settings.

> On hosted (MySQL) deployments the letter record is stored in the database; if the PDF
> file was cleared from disk, **Download** re‑creates it from the saved snapshot.

---

## 11. Holidays

Top menu → **Holidays**. Add festival/company holidays (paid, not deducted), delete them,
or **Load standard holidays** to bulk‑add the common set. Sat/Sun are already off. After
changing holidays for a month, **Recalculate** that month's payroll so day counts update.

---

## 12. Projects & assignments

Top menu → **Projects**. Add projects/clients, open one to edit or **Assign** employees
(role + from/to dates). Use **End** to stop an assignment (keeps history) rather than
deleting. Assignment history shows on the employee report — useful for background
verification after someone leaves.

---

## 13. Settings & payroll rules

Top menu → **Settings**.

- **Company details:** Address, PAN, GSTIN (shown on payslips). Tick *Update company
  details on existing payslips* to also refresh old slips' text (never changes amounts).
- **Logos:** company logo and a separate payslip logo.
- **Email/SMTP:** host, port, sender email + app password, sender name, and
  *Auto‑email on Paid* on/off.
- **Payroll rules:**
  - *Unmarked = Present* — blank working days count as paid (off = count as Absent/LOP).
  - *Full day hours* (default 8).
  - *Allow weekend work* — approved Sat/Sun work counts as Overtime.
- **Database Backups** — create / download / delete backups (§9, local SQLite only).

Changing payroll rules affects the **next recalculation** — recalc the months you want updated.

---

## 14. Common tasks → where to go

| I want to… | Go here |
|---|---|
| Add / edit an employee | Employees → Add / Edit |
| Change a salary | Employees → Edit → Payroll → Recalculate |
| Fix a wrong deduction | Employees → Timesheet (correct the day) → Payroll → Recalculate |
| Approve submitted attendance | Timesheets → Approve/Reject |
| Add a bonus for a month | Payroll → row → + Bonus/Allowance |
| Generate payslips | Payroll → Generate / Recalculate |
| Download / email a payslip | Payroll → PDF / Email |
| Record a payment | Payroll → Mark Paid |
| Correct a paid payslip | Payroll → Unmark Paid → fix → Recalculate → Mark Paid |
| Export payroll / bank sheet | Payroll → ⬇ Payroll (Excel) / 🏦 Bank Transfer Sheet |
| Generate an offer / appointment / experience letter | Letters (or employee → Generate a letter) |
| See who changed what | Activity |
| Make / download a backup | Settings → Database Backups |
| Add / remove holidays | Holidays |
| Manage projects | Projects |
| Company details / logo / email / rules | Settings |

---

## 15. Troubleshooting

| Problem | Fix |
|---|---|
| Leave balance looks wrong | Open **Dashboard** (it re‑syncs balances), or check the day statuses in the employee's Timesheet. |
| Salary change didn't reflect | The payslip is **Paid** (locked) or you didn't **Recalculate**. Unmark Paid, edit, recalculate. |
| "Cannot generate future month" | Correct behaviour — wait until the month starts and timesheets are filled. |
| Email fails (`535 BadCredentials`) | Wrong/expired Gmail App Password or 2‑Step Verification off. Create a new App Password in Settings. |
| Need to undo a bad edit | Restore the latest database backup (§9), or the provider's backup on hosted MySQL. |
| Forgot admin password | See GUIDE.md §11 (reset via source / fresh DB — back up first). |
| A trainee's payslip shows CL/EL | Their **Employment Type** was not *Trainee/Intern/Probation* when the slip was generated. Set the correct type (Employees → Edit) and **Recalculate** that month. Slips that are already **Paid** keep the format frozen at generation — Unmark Paid, recalculate, then Mark Paid again if you need to re‑issue it. |
| A confirmed employee's *old training* slip still shows leave | If the person is now *Full‑time*, changing their type would remove their **current** leave. Only re‑issue the historical training month if you Unmark Paid → Recalculate while their type is temporarily set to *Trainee*, then restore *Full‑time*. Ask before doing this on paid records. |

---

*Built for Z‑Nxt Consulting Services. For installation see README.md; for hosting see
DEPLOY.md / MYSQL_SETUP.md; for code‑level changes see GUIDE.md; for exact data‑editing
steps see DATA-EDITING-GUIDE.md.*
