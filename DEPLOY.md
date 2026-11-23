# Z-Nxt Payslip: Production Deployment Guide

This guide covers the hosting options for the application. It handles employee
personal and bank details, attendance, salary, and payslips. Free/public hosting
is temporary and not backed up; only transfer records there if your organization
allows the transfer and you accept the retention and exposure risks. Keep the
local database and files as the authoritative copy.

## 1. Choose where to host

| Option | Best for | Important trade-off |
|---|---|---|
| Linux VPS + MySQL/PostgreSQL, or SQLite on one VPS | Recommended for real use and predictable storage | You maintain OS updates, firewall, web server, and backups. SQLite is for a single server. |
| [Render](https://render.com), Railway, or another application platform | Easier setup and managed deployment | Attach a persistent volume for uploaded files; free/ephemeral filesystems are not durable. |
| Free application hosting | A short demonstration or time-limited test | Restarts/redeploys may erase files; database expiry and free-plan limits apply. |

Any Linux VPS provider can work (for example, a cloud VM from a provider you
already use). Use a managed database if possible, and keep the app's writable
data directory on persistent storage. The app supports MySQL and PostgreSQL
connection URLs. SQLite is also suitable for a single VPS if its disk is
persistent and backed up; do not use that setup across multiple app servers.
Examples of VPS providers include [DigitalOcean Droplets](https://www.digitalocean.com/products/droplets),
[Hetzner Cloud](https://www.hetzner.com/cloud/), and [AWS Lightsail](https://aws.amazon.com/lightsail/).
These are examples, not endorsements; confirm current prices, regions, backup
options, and support before choosing.
Ordinary shared hosting that only runs PHP/static sites is not sufficient; the
provider must support Python WSGI applications and persistent writable storage.

### Free hosting: demo only

Free hosting is suitable for a demonstration with dummy data. Existing
employee/payroll records can technically be migrated for a short test, but that
does not make the free plan reliable or private infrastructure. Render documents that free web
services have an ephemeral filesystem, spin down when idle, and free Postgres
databases expire after 30 days; see the current
[Render free-instance limitations](https://render.com/docs/free). Oracle's
[Always Free compute](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
is a VM rather than managed application hosting; capacity can be unavailable
and idle instances may be reclaimed. "Small dataset" does not reduce the
sensitivity of bank, identity, attendance, salary, or password data.

Keep the original database and files on a computer or server controlled by your
organization. For routine employee access, use infrastructure and storage
approved and administered by your organization, with HTTPS, backups, and
access controls.

## 2. Prepare the project safely

1. Keep the code in a private Git repository if the repository contains any
   non-public project details. Never add `.env`, `instance/`, or
   `mysql/data_mysql.sql`; these may contain credentials, password hashes,
   employee PII, and payroll history.
2. Before pushing, check that sensitive files are ignored:

   ```bash
   git check-ignore -v .env instance/payslip.db mysql/data_mysql.sql
   ```

   If a sensitive file was already committed, `.gitignore` does not remove it
   from Git history. Remove it from the repository, purge the exposed history
   where appropriate, and rotate any exposed credentials.
3. Choose a supported Python 3 version. `runtime.txt` currently selects Python
   3.12.7 for hosts that honor that file.
4. Create a long random `SECRET_KEY` and a separate one-time
   `INITIAL_ADMIN_PASSWORD` for the server. Do not reuse an example value or
   share these credentials. Production mode will refuse to start without a
   secret key or, on a fresh database, the initial admin password.
5. If using a managed database, create an empty database and restricted
   database user. Allow connections only from the app server where the provider
   supports IP restrictions. Keep the database URL private. For one VPS using
   SQLite, skip this step and do not set `DATABASE_URL`.

### 2.1 Put the code in a private GitHub repository

Create a **private, empty** repository on GitHub (do not initialize it with a
README or license). In PowerShell, from the project folder, run:

```powershell
git init
git add -A
git status --short
git check-ignore -v .env instance/payslip.db mysql/data_mysql.sql
```

Check that the status does not list `.env`, anything under `instance/`, or
`mysql/data_mysql.sql`. The ignore check should show rules for those paths.
If any sensitive file is already tracked, stop and remove it from the
repository/history before pushing. Then commit and connect the empty GitHub repo:

```powershell
git commit -m "Prepare Z-Nxt Payslip deployment"
git branch -M main
git remote add origin https://github.com/YOUR-ACCOUNT/YOUR-PRIVATE-REPO.git
git push -u origin main
```

Replace the URL with the private repository URL you created.

## 3. Recommended production setup: Linux VPS

The example below assumes Ubuntu 24.04, a domain name, and persistent disk.
Adapt package commands for other Linux distributions. You may use a hosted
MySQL/PostgreSQL database, or SQLite on this one VPS.

### 3.1 Install the server packages

Connect to the server over SSH, then run:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv nginx
python3 --version
```

Use a Python version supported by the pinned dependencies (Python 3.12 is the
configured host runtime). Add a firewall rule at the cloud provider and/or
enable UFW so only SSH and web traffic are public:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
```

Do not open the app's Gunicorn port `8000` to the public internet; Nginx will
proxy to it on the server itself.

### 3.2 Create a service account and download the code

After completing section 2.1, use the private repository on the VPS. Do not
push runtime data or SQL exports. Then connect to the VPS over SSH and run:

```bash
sudo adduser --system --group --home /opt/znxt-payslip --no-create-home znxtpayslip
sudo mkdir -p /opt/znxt-payslip /var/lib/znxt-payslip
sudo chown -R znxtpayslip:znxtpayslip /opt/znxt-payslip /var/lib/znxt-payslip
sudo -u znxtpayslip git clone https://github.com/YOUR-ACCOUNT/YOUR-PRIVATE-REPO.git /opt/znxt-payslip
```

Replace the example repository URL with yours. If using a private repository,
configure a deploy key for read-only access rather than putting a GitHub
password or token into the command or repository URL.

Create a virtual environment and install the application's pinned requirements:

```bash
sudo -u znxtpayslip bash -lc 'cd /opt/znxt-payslip && python3 -m venv .venv && .venv/bin/pip install --upgrade pip && .venv/bin/pip install -r requirements.txt'
```

### 3.3 Configure private environment variables

Generate a secret key:

```bash
openssl rand -hex 32
openssl rand -hex 16
```

Use the first output for `SECRET_KEY` and the second for
`INITIAL_ADMIN_PASSWORD`.

Create a root-readable environment file:

```bash
sudo nano /etc/znxt-payslip.env
```

Add the following, replacing every example value. Use either MySQL or
PostgreSQL, not both. If using SQLite on this single server, omit
`DATABASE_URL` entirely:

```ini
SECRET_KEY=PASTE_THE_RANDOM_VALUE_HERE
APP_ENV=production
INITIAL_ADMIN_PASSWORD=PASTE_A_SEPARATE_RANDOM_PASSWORD_HERE
INSTANCE_DIR=/var/lib/znxt-payslip
DATABASE_URL=mysql://DB_USER:URL_ENCODED_PASSWORD@DB_HOST:3306/DB_NAME
```

For PostgreSQL, use:

```ini
DATABASE_URL=postgresql://DB_USER:URL_ENCODED_PASSWORD@DB_HOST:5432/DB_NAME
```

If the database password contains URL-reserved characters, URL-encode them
before putting the value in the connection URL. Use the database provider's
required SSL options and CA certificate if it requires them. Protect the file:

```bash
sudo chown root:root /etc/znxt-payslip.env
sudo chmod 600 /etc/znxt-payslip.env
```

`INSTANCE_DIR` is the persistent directory for the SQLite file (if used), PDFs,
photos, uploaded proofs/documents, company images, and SQLite backups. The
service account must be able to write there. Do not put this data under a
temporary build/release directory.

### 3.4 Run Gunicorn with systemd

Create the service file:

```bash
sudo nano /etc/systemd/system/znxt-payslip.service
```

Use this configuration:

```ini
[Unit]
Description=Z-Nxt Payslip web application
After=network.target

[Service]
User=znxtpayslip
Group=znxtpayslip
WorkingDirectory=/opt/znxt-payslip
EnvironmentFile=/etc/znxt-payslip.env
ExecStart=/opt/znxt-payslip/.venv/bin/gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 8 --timeout 120 wsgi:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Enable and start it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now znxt-payslip
sudo systemctl status znxt-payslip --no-pager
sudo journalctl -u znxt-payslip -n 100 --no-pager
```

The first startup creates the database tables and, if no admin exists, creates
the `ADMIN` account using `INITIAL_ADMIN_PASSWORD`. It forces that account to
change its password after login. Keep the service bound to `127.0.0.1` until
the first-login password is changed.

From your own computer, open an SSH tunnel:

```bash
ssh -L 8000:127.0.0.1:8000 YOUR-SSH-USER@YOUR-SERVER-IP
```

Open <http://127.0.0.1:8000>, sign in with employee code `ADMIN` and the
`INITIAL_ADMIN_PASSWORD` from the protected server environment file, and change
the password when prompted. Do not publish the site before this is complete.
After successfully changing it, remove `INITIAL_ADMIN_PASSWORD` from the
environment file and restart the service; the app will not need this one-time
secret again unless it has to create an admin on a new empty database.

### 3.5 Add a domain name, Nginx, and HTTPS

At your DNS provider, point the domain's `A` record to the VPS public IPv4
address. Then create an Nginx site:

```bash
sudo nano /etc/nginx/sites-available/znxt-payslip
```

```nginx
server {
    listen 80;
    server_name payslip.example.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 10m;
    }
}
```

Replace `payslip.example.com` with your domain, then enable and check the site:

```bash
sudo ln -s /etc/nginx/sites-available/znxt-payslip /etc/nginx/sites-enabled/znxt-payslip
sudo nginx -t
sudo systemctl reload nginx
```

Install Certbot and request a certificate (the domain's DNS must already point
to this server):

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d payslip.example.com
```

Replace the example domain with yours. Verify that the site uses HTTPS before
allowing employee logins. For other Linux distributions, see
<https://certbot.eff.org/>.

### 3.6 Verify the live deployment

1. Open the HTTPS domain and confirm the login page loads.
2. Sign in with the changed admin credentials.
3. Verify Employees, Attendance, Payroll, Payslips, Letters, Settings, and
   Activity Log.
4. Create a test employee with dummy data, generate a test payslip, and verify
   its PDF and download.
5. Upload a test image/document, restart the service, and confirm it is still
   available.
6. Check logs with `sudo journalctl -u znxt-payslip -n 100 --no-pager`.
7. Remove test data before real use. Configure and periodically test backups
   for both the database and `/var/lib/znxt-payslip`.

## 4. Deploy on Render Free and migrate existing database records

The repository's [`render.yaml`](./render.yaml) creates a Render Free web
service and a Render Free PostgreSQL database in Singapore. The web app serves
both pages and backend routes; no separate frontend hosting is needed. This
setup is time-limited and is **not production storage**:

- Render documents that a Free Postgres database has a 1 GB limit, expires
  30 days after creation, has no backups, and is deleted after its 14-day
  post-expiration upgrade grace period. See
  [Render's free-instance limitations](https://render.com/docs/free).
- A Free web service spins down after 15 minutes without traffic. Its filesystem
  is ephemeral: generated PDFs, uploaded files, photos, logos, and other local
  files are lost when it spins down, restarts, or deploys.
- The database migration transfers records, not the file contents under
  `instance/`. Historical payslip PDFs can be regenerated from their records,
  but uploaded photos, identity/education documents, payment proof images,
  logos/signatures, and local backups will not be present. Do not treat this as
  a complete or durable copy, or as the only copy.

You explicitly requested migrating the previous data to a third-party free
service. Before proceeding, ensure you are authorized to transfer all included
personal and payroll records. Keep the untouched local backup; never commit it
or upload it to GitHub.

### 4.1 Publish only the application code to a private GitHub repository

Complete section 2.1. In particular, confirm `.env`, `instance/`, and
`mysql/data_mysql.sql` are ignored before pushing. The Render service must build
from the private repository; do not add the existing database/uploads to that
repository.

### 4.2 Create both Render services from the Blueprint

1. Sign in to your own [Render dashboard](https://dashboard.render.com/).
2. Choose **New → Blueprint**, connect GitHub if prompted, and select the
   private repository containing this project.
3. Review the resources before applying. The Blueprint creates `znxt-payslip`
   (Free web service) and `znxt-payslip-db` (Free Postgres, Singapore).
   Confirm both show the **Free** plan; Render may change plan availability.
4. Enter a random one-time `INITIAL_ADMIN_PASSWORD` when Render prompts for it.
   Render generates `SECRET_KEY`. Do not share either value in chat or commit
   them to files.
5. Apply the Blueprint and wait until Postgres reports **Available** and the
   web service reports **Live**. Open the service URL once to make sure the
   login page loads.

The web app uses the database's internal Render connection. The local
migration below requires the database's **external connection URL**. Copy it
from the database's **Connect** menu and temporarily allow your current public
IP in the database's inbound IP rules. Avoid `0.0.0.0/0` if a narrower rule is
available. Remove the temporary external access rule after migration; the web
service continues using its internal connection.

### 4.3 Back up locally, then migrate records once

1. In Windows PowerShell, from the project folder, stop your local app and make
   a protected offline copy of the `instance/` folder. Keep the original local
   database unchanged.
2. Confirm `.venv` has the project requirements installed. Paste the external
   Postgres URL at the prompt (do not put it into project source or commit it):

   ```powershell
   $env:DATABASE_URL = Read-Host "Paste the Render EXTERNAL Postgres URL"
   ```

3. Run the migration:

   ```powershell
   .\.venv\Scripts\python.exe .\migrate_data.py
   ```

   This operation **replaces rows in the destination tables**. Run once, only
   against the new Render database. Do not run it again after real online users
   start changing data, or their updates will be overwritten by the local copy.
4. When it finishes, remove the URL from the current PowerShell session and
   remove/limit the temporary external database IP rule:

   ```powershell
   Remove-Item Env:DATABASE_URL
   ```

5. The SQL records transfer, but uploads and generated files do not. Render
   Free has no persistent web disk, so even files copied onto the running
   service would be lost on spin-down/restart. Historical pages may refer to
   PDFs/images that are unavailable on this Free deployment.

### 4.4 Sign in and check the temporary deployment

After migration, log in using the existing admin credentials from the local
system. The password hash is migrated along with the records; the generated
`INITIAL_ADMIN_PASSWORD` does not replace it. If the local admin account still
uses a default/weak password, change it immediately before sharing the URL.
Verify several employee records, attendance entries, and historical payslips.
Do not upload new real documents: the Free web filesystem is temporary.

If a genuinely durable website with all historical files is required, upgrade
to a persistent deployment before relying on the online copy. Before the
Render Postgres expiration date, either upgrade the database or export/migrate
the records to an approved durable database. The local database remains the
recovery copy until you have verified a durable migration and tested backups.

## 6. Updates, backups, and support

- To deploy code updates on the VPS, pull the approved change, install updated
  dependencies if `requirements.txt` changed, then restart:

  ```bash
  sudo -u znxtpayslip bash -lc 'cd /opt/znxt-payslip && git pull --ff-only && .venv/bin/pip install -r requirements.txt'
  sudo systemctl restart znxt-payslip
  sudo systemctl status znxt-payslip --no-pager
  ```

- Back up the SQL database with the database provider's backup/export feature.
  Back up the persistent `INSTANCE_DIR` separately; it stores uploaded and
  generated files. Restore-test both backups periodically.
- Update the OS and dependencies regularly. Restrict database access and
  administrator access; require strong unique passwords and HTTPS.
- See [ADMIN-GUIDE.md](./ADMIN-GUIDE.md) for app operations and
  [MYSQL_SETUP.md](./MYSQL_SETUP.md) for database/migration details.
