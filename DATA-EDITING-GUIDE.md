# Z‑Nxt Payslip – Complete Data Editing Guide

This guide explains, **step by step with the exact screen path**, how to change **any** data in the system — both for the **current month** and for **history (past months)**.

> **Who can edit?** Everything below (except an employee filling their own timesheet / changing their own password) is done by an **Admin** account. Log in as admin first.

---

## 0. Core concepts you must understand first

Read this once — it explains *why* some edits behave the way they do.

| Concept | What it means |
|---|---|
| **Employee profile** | The master record (name, salary, bank, PAN, etc.). Changing it affects **future** payslips immediately. Past payslips are **frozen** unless you re-sync (see §3.3). |
| **Payslip = frozen snapshot** | When a payslip is generated, it saves a *copy* of the salary + employee + company details of that moment. So changing salary later does **not** silently rewrite old payslips. |
| **Status: Generated vs Paid** | `Generated` = editable, can be recalculated. `Paid` = **locked** (protected). To change a Paid payslip you must **Unmark Paid** first. |
| **Recalculate** | The button **"Generate / Recalculate Payslips"** on the Payroll page rebuilds payslips for the selected month from the current attendance + current salary. It **skips Paid** payslips. |
| **Leave cycle** | Half‑yearly: **Apr–Sep** and **Oct–Mar**. Each new cycle: **CL resets to 6** (unused CL lapses), **EL += 3** (EL carries forward). CL/EL balances are **derived** — they are recomputed automatically from approved attendance. |
| **Unmarked = Present** | A setting: if a working day has no attendance record, it is counted as **Present (paid)** by default. Turn it off to count blank days as **Absent (LOP)**. See §10. |

**Golden rule for editing history:** a `Paid` payslip is locked. Always **Unmark Paid → make your change → recalculate → Mark Paid again**.

---

## 1. Logging in and navigation

1. Open the app in the browser (or the desktop app).
2. Log in with **Employee Code or Email** + password.
3. The top menu (admin) has: **Dashboard · Employees · Timesheets · Payroll · Projects · Holidays · Settings**.

> Default admin (first run only): `admin@znxt.com` / `admin123`.

---

## 2. Change EMPLOYEE details (name, department, bank, PAN, etc.)

**Path:** `Employees` → find the person → **Edit** button.

Step by step:
1. Top menu → **Employees**.
2. (Optional) Use the search box to find the employee.
3. Click **Edit** on that employee's row (`/admin/employees/<id>/edit`).
4. Change any field. Editable fields include:
   - **Identity:** Employee Code, Name, Email, Role (admin/employee)
   - **Job:** Department, Designation, Joining Date, Employment Type, Work Location, Reporting Manager
   - **Personal:** Father/Mother name, DOB, Gender, Marital status, Blood group, Phone(s), Address, Permanent address, Emergency phone
   - **Statutory / IDs:** PAN, Aadhaar, UAN, PF number, ESI number
   - **Salary:** Basic, HRA, Allowances (**Gross = Basic + HRA + Allowances**, calculated automatically)
   - **Bank:** Bank name, Account number, IFSC
   - **Leave opening balances:** Opening CL, Opening EL (see §6)
   - **Resignation / last working day** (see §2.2)
   - **Profile photo** (upload / remove)
5. Click **Save**.

> **Important:** changes here apply to **new/recalculated** payslips. To also push identity/bank/PAN changes onto **already‑generated** payslips, tick **"Sync details to existing payslips"** before saving (§3.3). This never changes past salary amounts — only identity/bank/company fields.

### 2.1 Add a new employee
`Employees` → **Add Employee** button (`/admin/employees/new`) → fill the form → **Save**.
- Leave **Employee Code** blank to auto‑generate it (initials + joining date).
- Leave **password** blank to auto‑create a temporary password that is emailed to the employee (they must change it on first login).

### 2.2 Deactivate / mark an employee as left
1. **Employees → Edit**.
2. Set **Resignation / last working day**.
3. Save. If the date is today or earlier, the employee becomes **inactive** automatically (they stop appearing in new payroll and stop accruing leave after that month).
- To manually re‑activate: untick/tick the **Active** checkbox and clear the resignation date.

### 2.3 Reset an employee's password
**Path:** `Employees` → **View** → **Reset Password** button.
- A new temporary password is generated and emailed; the employee must change it at next login.

---

## 3. Change SALARY (current month and past months)

Salary lives on the employee profile (Basic + HRA + Allowances). Changing it affects payslips depending on their status.

### 3.1 Change salary going forward (normal case)
1. **Employees → Edit** → change **Basic / HRA / Allowances** → **Save**.
2. Go to **Payroll**, select the month, click **Generate / Recalculate Payslips**.
3. All `Generated` payslips for that month now use the new salary. `Paid` ones are untouched.

### 3.2 Fix salary on a PAST month's payslip
1. **Payroll** → choose the **Month** and **Year** of the past month (dropdowns, top‑right).
2. If the payslip is **Paid**, click **Unmark Paid** on that row first (it becomes `Generated`).
3. Make sure the employee's salary is correct (**Employees → Edit**).
4. Click **Generate / Recalculate Payslips** → the row recalculates with the correct salary.
5. (Optional) **Mark Paid** again with the correct payment date.

### 3.3 Update identity/bank details on already‑issued payslips (without changing amounts)
- **Per employee:** Employees → Edit → tick **"Sync details to existing payslips"** → Save.
- **Company‑wide details (address/PAN/GSTIN/logo):** Settings → tick **"Update company details on existing payslips"** → Save.
- These update name/bank/PAN/company text on old payslips but **never** change salary, earnings, deductions, or net.

---

## 4. Change ATTENDANCE / TIMESHEET (this is what drives deductions)

Attendance determines Present / Leave / Absent and therefore the salary deduction. There are two ways in.

### 4.1 Approve or edit what an employee submitted (pending items)
**Path:** `Timesheets` (`/admin/attendance`).
1. Top menu → **Timesheets**. Pending entries are grouped per employee.
2. For each day you can **change the Status, Hours, and Note** inline before approving.
3. Click **Approve** to accept (edits are saved and applied), or **Reject** to delete an entry (the employee can re‑submit).
4. On approval, leave balances are recalculated automatically.

### 4.2 Edit ANY week for ANY employee — including PAST months (admin override)
**Path:** `Employees` → **Timesheet** button (`/admin/timesheet/<id>`).
1. Top menu → **Employees** → click **Timesheet** on the person's row.
2. Use **← Previous week / Next week →** to navigate to the exact week you want (works for any past or future week).
3. For each day set the **Status** (Present, WFH, Half Day, CL, EL, Absent, Overtime), **Hours**, and **Note**.
   - Leaving a day's status **blank deletes** that entry.
   - Entries edited here are **directly approved**.
4. Click **Save**.
5. Leave balances recompute automatically.
6. **Then go to Payroll and Recalculate** the affected month so the payslip reflects the change (see §7.1). Unmark Paid first if it was Paid.

**Status meanings for payroll:**
- `Present` / `WFH` → full paid day.
- `CL` / `EL` → paid leave **if balance is available**; if the balance is exhausted the system automatically converts the extra to **Absent (LOP)** and it gets deducted.
- `Half Day` → half day's pay deducted.
- `Absent` → full day deducted.
- `Overtime` → weekend/extra work (only if "Allow weekend work" is on).

---

## 5. Fix a wrong deduction (leave counted as absent, etc.)

If an employee was deducted but you believe it was wrong, check in this order:

1. **Is the day marked correctly?** `Employees → Timesheet` → open that week. If a leave day shows as `Absent`, change it to `CL`/`EL` and Save.
2. **Does the employee actually have leave balance left?** `Employees` list shows current **CL** and **EL** columns. Remember CL is **6 per Apr–Sep / Oct–Mar cycle**, EL is 3 per cycle (carries forward). If the balance was already used earlier in the cycle, a later leave **correctly** becomes LOP.
3. **See the full picture:** `Employees → View` shows the payslip history; open the month's payslip to see the leave ledger (opening/taken/closing CL & EL).
4. After any fix: **Payroll → Recalculate** that month (Unmark Paid first if needed).

---

## 6. Change LEAVE balances (CL / EL)

Leave balances are **derived** (auto‑computed) from approved attendance + the cycle policy. You don't edit the live balance directly; you edit the inputs:

- **Opening balances (for a new/joining employee or to credit prior service):**
  `Employees → Edit` → **Opening CL / Opening EL** → Save. These apply at the employee's first tracked cycle and then roll forward through the cycle rules.
- **To correct leave usage:** fix the attendance days (§4.2) — e.g. change an `Absent` to `CL`. Balances recompute on Save.
- **Policy (fixed in the system):** every cycle **CL resets to 6**, **EL adds 3 and carries forward**. Cycles start **1 April** and **1 October**.
- **Trainees / Interns / Probation = 0 paid leave.** If the employee's **Employment Type** (Employees → Edit) is *Trainee*, *Intern*, or *Probation*, the system forces their CL and EL to **0**, so every CL/EL day becomes **unpaid (LOP)**. On confirmation, change the type to *Full-time* and set Opening CL/EL to start their leave.

> Example: an employee who used all 6 CL in April has **0 CL for May–September**; any further leave that half‑year is LOP. On **1 October** they get a fresh 6 CL again automatically.

---

## 7. PAYROLL & PAYSLIPS

**Path:** top menu → **Payroll** (`/admin/payroll`). Choose **Month** + **Year** at the top‑right.

### 7.1 Generate or recalculate payslips
- Click **Generate / Recalculate Payslips**. This (re)builds payslips for **every active employee** for the selected month from current attendance + current salary.
- It **creates** missing payslips and **updates** `Generated` ones. It **skips `Paid`** payslips (unmark them first to change).
- **Future months are blocked:** you cannot generate a month later than the current month (those days haven't happened yet). Wait until the month has started and timesheets are filled. The current month and past months work normally.

### 7.2 View / download / email a payslip
- **View** → on‑screen payslip. **PDF** → download the PDF. **Email** → send the PDF to the employee's email.

### 7.3 Add a Bonus / Allowance (extra earning) for a month
**Path:** Payroll → row → **+ Bonus/Allow.** button.
1. Click **+ Bonus/Allowance** on the employee's row.
2. Choose a label (Bonus, Outstation Allowance, Special Allowance, Incentive, Arrears, Other) and enter the **amount**.
3. Save. It is added on top of base salary as a separate earning line and is **not** reduced by LOP.
4. To remove it, click the delete (×) next to the adjustment.
- Recalculating the month keeps these adjustments (they auto‑reload).

### 7.4 Mark a payslip as Paid (and set the payment date)
**Path:** Payroll → row → **Mark Paid**.
1. Click **Mark Paid**.
2. Enter the **Payment date** (this date is what appears on the payslip — see note), **Payment mode** (NEFT/IMPS/UPI/Cheque/Cash), optional **Ref/UTR**, and an optional **proof** screenshot.
3. Save. The row shows **Paid** with the date.

> **Note (document date):** once a payslip is Paid, the payslip PDF shows the **payment date** as the "Generated on" date (so a slip paid early or late always reads consistently with the pay date).

### 7.5 Undo a payment / correct a Paid payslip
**Path:** Payroll → row → **Unmark Paid**.
1. Click **Unmark Paid** → status returns to `Generated`, payment info cleared.
2. Make your correction (salary §3.2, attendance §4.2, bonus §7.3).
3. **Recalculate**, then **Mark Paid** again with the correct details.

---

## 8. HOLIDAYS

**Path:** top menu → **Holidays** (`/admin/holidays`).
- **Add:** enter the **date** + **name** → Add. Company holidays are paid (not deducted).
- **Delete:** click delete on a holiday row.
- **Load standard list:** click **Load standard holidays** to bulk‑add the common set.
- After changing holidays for a month, **Recalculate** that month's payroll (§7.1) so day counts update.

---

## 9. PROJECTS & assignments

**Path:** top menu → **Projects** (`/admin/projects`).
- **Add project:** fill name/client/dates → Add.
- **Open a project** to edit its details, or **Assign** employees (role + from/to dates).
- **End** an assignment (sets an end date) or **Remove** it.
- **Delete** a project from its row.

---

## 10. COMPANY SETTINGS & payroll rules

**Path:** top menu → **Settings** (`/admin/settings`).
Editable here:
- **Company details:** Address, PAN, GSTIN → shown on payslips. (Tick **"Update company details on existing payslips"** to apply to old slips too.)
- **Logos:** company logo and a separate payslip logo (upload/remove; PNG/JPG).
- **Email/SMTP:** SMTP host, port, sender email, sender password (app password), sender name; **Auto‑email on Paid** on/off.
- **Payroll rules:**
  - **Unmarked = Present** (on = blank working days count as paid; off = blank days count as Absent/LOP).
  - **Full day hours** (default 8).
  - **Allow weekend work** (counts approved Sat/Sun work as Overtime).
- **Database Backups** (card on this page): **Create backup now**, and **download** or **delete** existing backups. On the local SQLite setup the app also backs up automatically (daily + before each payroll run); on hosted MySQL, use your provider's backups.
- Click **Save**. Changing payroll rules affects the **next recalculation** — recalc the month(s) you want updated.

---

## 11. Education / documents

**Path:** `Employees → View` → Education section.
- **Add** a qualification (degree, institution, year, grade, etc.) and optionally upload a certificate (PDF/PNG/JPG).
- **Delete** a qualification from its row.

---

## 12. Editing HISTORY safely — the checklist

Use this whenever you touch a **past month**:

1. **Payroll** → select the correct **Month + Year**.
2. If the payslip is **Paid** → **Unmark Paid** (it unlocks to `Generated`).
3. Make the actual change:
   - Salary → **Employees → Edit** (§3.2)
   - Attendance/leave → **Employees → Timesheet**, navigate to that week (§4.2)
   - Bonus/allowance → **+ Bonus/Allowance** on the row (§7.3)
   - Holidays for that month → **Holidays** (§8)
4. Back on **Payroll** → **Generate / Recalculate Payslips** for that month.
5. Verify with **View** / **PDF**.
6. **Mark Paid** again (set the real payment date).

> If you only need to fix **identity/bank/company text** (not amounts) on old slips, you don't need to unmark — use the **sync** options (§3.3) instead.

---

## 13. Quick reference — task → path

| I want to change… | Go here |
|---|---|
| Employee name / bank / PAN / photo | Employees → **Edit** |
| Employee salary | Employees → **Edit** (Basic/HRA/Allowances) → Payroll → **Recalculate** |
| Opening CL/EL | Employees → **Edit** → Opening CL/EL |
| Reset password | Employees → **View** → **Reset Password** |
| Deactivate / mark left | Employees → **Edit** → Resignation date |
| Approve submitted attendance | **Timesheets** → Approve/Reject |
| Edit any day/week (past too) | Employees → **Timesheet** → navigate week → Save |
| Fix a wrong deduction | Employees → **Timesheet** (correct the day) → Payroll → **Recalculate** |
| Add bonus/allowance | Payroll → row → **+ Bonus/Allowance** |
| Generate/recalculate payslips | Payroll → **Generate / Recalculate Payslips** |
| Download/email payslip | Payroll → **PDF** / **Email** |
| Mark payment / set pay date | Payroll → **Mark Paid** |
| Correct a Paid payslip | Payroll → **Unmark Paid** → fix → Recalculate → Mark Paid |
| Add/remove holidays | **Holidays** |
| Projects & assignments | **Projects** |
| Company details / logo / email / payroll rules | **Settings** |
| Update old slips' company/identity text | Employees Edit **or** Settings → tick the **sync** box |
| Export month's payroll (Excel) / bank sheet | Payroll → **⬇ Payroll (Excel)** / **🏦 Bank Transfer Sheet** |
| Generate an offer / appointment / experience letter | **Letters** (or Employees → View → *Generate a letter*) |
| See who changed what (audit trail) | Top menu → **Activity** |
| Create / download a database backup | **Settings** → *Database Backups* |

---

## 14. Cautions & backup

- **Back up first.** In the local/desktop build all data lives in `instance/payslip.db` (and files under `instance/`) — the app keeps automatic snapshots in `instance/backups/` (daily + before each payroll run) and you can make one from **Settings → Database Backups**; also copy the whole `instance/` folder before large edits. In this hosted deploy build it uses the configured cloud database (`DATABASE_URL`) instead, so rely on your provider's automated backups.
- **Paid payslips are protected** — recalculation ignores them on purpose. Unmark to change.
- **Always recalculate** the affected month after changing salary, attendance, holidays, or payroll rules.
- **Leave is policy‑bound** (6 CL / 3 EL per half‑year). You cannot exceed it as paid leave; the surplus becomes LOP by design.
- Recalculating updates amounts to the **current** salary — if you truly need a past month at an old salary, do not recalculate that month (or set the salary back first).
