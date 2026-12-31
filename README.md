# DataHub

A company file hub: project files (spreadsheets, presentations, PDF, Word, audio) with
permission-based access, search inside files, versions, trash and a full audit log.

This is **phase 1** on the test setup (Render + Neon, free plans). **Use sample data only**
until the move to production hosting.

## What is in phase 1

- Login; accounts created by an administrator and activated through a one-time email-confirmation link
- Four roles: administrator > manager (of a project group) > project manager (one per project) > employee (View or Upload)
- Projects and groups; a project you have no access to does not exist for you
- Access grants, changes and removals under the hierarchy rules; access requests with approve/decline
- Upload (type and size checks, exact-duplicate detection), new versions, rename, tags
- Search by name and by the words inside files; filters (project, type, uploader, tag, size, date); sort
- Download through a link that expires after 5 minutes; every download is logged
- Trash for 30 days with restore; permanent deletion by administrators only
- Audit log, including refused attempts

## Added in phase 2 (so far)

- **Folders** inside a project: create, rename, delete when empty, move files, browse by folder
- **Duplicate handling.** DataHub detects and asks; it never removes anything on its own.
  - Same name, different content: the upload stops and asks (new version, keep both, or skip)
  - Identical content in the same project is refused; in another project you can see, it is mentioned
  - Documents, slides and PDFs with nearly the same text (about 80% or more) are flagged
  - Spreadsheets only: rows repeated inside a file, rows already present in another spreadsheet of the
    project with the same columns, and records whose values differ between two spreadsheets (with examples).
    Case, spacing, number format and column order are ignored when comparing.
  - The uploader or a project manager and above decides on the Duplicates page: keep both, or move one to the trash
- Only row fingerprints are stored for these checks, not a second copy of the data

- **Client model.** Each project can have a model that defines its variables (name, type, unit, rules).
  - It lives in a Google Sheet that DataHub reads through the Google Sheets API (read-only); the same
    layout can also be uploaded as a file. The layout is in the template on the Client model page.
  - Check the sheet → problems are listed in plain words → changes since the last version are shown →
    a project manager or above approves → a numbered version is saved. Old versions can be restored.
  - Every spreadsheet in the project is matched to the model's variables (by name, label or alias) and its
    values are checked against the rules. Columns that match nothing wait for a project manager, and
    the choice is remembered for that project only.

## Added in phase 3

- **Preview.** PDFs and audio open on the file page through a short-lived link. Word, PowerPoint and
  spreadsheets are shown as a plain rendering (text, slides, the first 100 rows). A preview needs the
  same access as a download and is logged the same way.
- **Notifications** inside the site: access given, changed or removed; access requests and their
  outcome; possible duplicates; columns waiting to be matched. Nobody is notified of their own action.
- **Google Sheets registers.** DataHub writes a copy of its registers (projects, access, files, audit
  log) into Google Sheets: one company-wide sheet and, optionally, one per project that holds that
  project only. Sheets with changes are rewritten every few minutes and all of them once a day, so
  edits made by hand in a sheet do not last. File contents are never written.

## Added after phase 3

- **Common contacts.** A spreadsheet sheet with a name column and an email or phone column is read as
  a contact list when it is uploaded. The Common contacts page gathers these people across every
  project the user has access to (and only those), lists the same person once with every project
  and file they were found in, and has search, filters and sorting. Contacts belong to their file:
  a new version replaces them, the trash hides them, and deleting the file for good deletes them.

- **Linked Google Sheets.** A Google Sheet can be added to a project by its link. The sheet stays
  in Google, which holds the master copy; DataHub keeps a copy that is refreshed every few seconds
  while someone has it open and every minute otherwise, and runs search, duplicate checks, the model
  check and contacts on it. Anyone with access to the project can edit cells and add rows from
  DataHub: the change is written to Google first. Each edit carries the value the person was looking
  at, and is refused if the cell has changed since, so nobody overwrites anyone silently. Edits to
  one sheet are taken one at a time with a single short lock, so there is nothing to deadlock.
  Formula cells are read-only here. The sheet must be shared with the service account as an Editor.

Not built: virus scan and audio transcription (need a paid worker).

With SMTP configured, DataHub emails account set-up links, access requests (to the project manager,
the group's managers and administrators) and their answers (to the person who asked). The reason
typed with a request is not emailed. Switching off "Access updates" stops the access emails. Without
SMTP the administrator is shown the set-up link instead. All other notifications are in-site only.
Render's free web services block SMTP ports, so email needs a paid plan or another host.

## How it is put together

| Part | Where |
|---|---|
| Website (React) | `frontend/` |
| API (FastAPI, Python) | `backend/app/` — access rules live in `permissions.py`, duplicate checks in `dedupe.py` and `rows.py` |
| Database tables and migrations | `backend/app/models.py`, `backend/alembic/` |
| Tests | `backend/tests/` (run on every push by GitHub Actions) |
| Deployment | `Dockerfile`, `render.yaml` |

One Render service runs the API and serves the website from the same address.

## Set up the test site (about 15 minutes)

### 1. Neon (database)
1. Create a project at neon.tech (free plan). Pick the region closest to your Render region.
2. On the project dashboard press **Connect** and copy the connection string
   (it starts with `postgresql://`). Keep it private: it contains the database password.

### 2. Render (the site)
1. At render.com choose **New → Blueprint** and connect this GitHub repository.
   Render reads `render.yaml` and proposes one free web service called `datahub`.
2. Render asks for three values:
   - `DATABASE_URL` — the Neon connection string
   - `BOOTSTRAP_ADMIN_EMAIL` — the email of the first administrator
   - `BOOTSTRAP_ADMIN_PASSWORD` — a long password for that administrator
3. Press **Apply**. The first build takes a few minutes. The tables are created automatically.
4. Open the service's address (`https://….onrender.com`) and log in as the administrator.
5. Afterwards, delete `BOOTSTRAP_ADMIN_PASSWORD` from the service's Environment page.
   It is only used when no administrator exists yet.

Every push to `main` redeploys the site.

### 3. First steps in the site
1. **Users and groups** → add a project group (for example a department or client portfolio).
2. Add users. Each one gets a one-time link to confirm their email and set a password.
   On the test setup the link is shown to you to pass on.
3. **Projects** → New project. Then **Access** to name a project manager and give people View or Upload.

### Limits of the free test setup
- The service sleeps after about 15 minutes without visitors; the next visit takes up to a minute.
- **Uploaded files are temporary.** They live on the service's own disk and are wiped at every
  restart or deploy (the database records remain, the downloads stop working). For files that
  last, create an S3 bucket and set on Render: `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_REGION`,
  `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`. Keep the bucket private.
- Uploads are capped at 50 MB here (`MAX_UPLOAD_MB`); the free service has little memory.
- No virus scan: each upload is logged as "Virus scan skipped (test mode)".

## Connect Google Sheets (for client models)

1. In the Google Cloud console create a project, then enable the **Google Sheets API** for it.
2. Under **IAM & Admin → Service accounts** create a service account (no roles needed).
3. Open it, go to **Keys → Add key → Create new key → JSON**. A file downloads. Keep it private.
4. On Render, open the service's **Environment** page and add `GOOGLE_SERVICE_ACCOUNT_JSON`
   with the whole content of that file as its value. Save; the service restarts.
5. In DataHub, the Client model page of a project now shows the service account's email address.
   Share the model's Google Sheet with that address as a **Viewer**, paste the sheet's link, and
   press **Check the sheet for changes**.

DataHub only reads model sheets, and only those shared with that address.

For the **registers** (Sheets registers in the admin menu): create an empty Google Sheet, share it with
the same address as an **Editor**, and paste its link. Use a separate sheet for each register. Whoever
can open a register sheet can read all of it, so share the company-wide one only with people who may
see every project.

## Settings

All settings are environment variables; see `backend/.env.example`. Secrets are never stored in this repository.

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `SECRET_KEY` | Signs login sessions and download links (Render generates it) |
| `TEST_MODE` | `true` on the test setup. With `false`, uploads are rejected unless `ALLOW_UNSCANNED_UPLOADS=true` |
| `ALLOW_UNSCANNED_UPLOADS` | `true` accepts uploads without a virus scan (no scanner is built in). Each one is logged |
| `COOKIE_SECURE` | `true` whenever the site is served over https |
| `MAX_UPLOAD_MB` | Largest upload |
| `STORAGE_BACKEND` | `local` (temporary) or `s3` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Optional: send set-up links and access-request emails |
| `ASK_ENABLED`, `ASK_MODEL_ID`, `ASK_REGION`, `ASK_DAILY_LIMIT` | Optional: the assistant (below). Off by default; region `ap-south-1`, 50 questions per person per day |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Optional: the service account key that lets DataHub read model sheets and write registers |
| `PUBLIC_URL` | Address used in emailed links (on Render it is detected automatically) |

## Working on it locally

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # then edit DATABASE_URL and the BOOTSTRAP_ADMIN_* values
alembic upgrade head
uvicorn app.main:app --reload
```

```bash
cd frontend
npm install
npm run dev                   # http://localhost:5173
```

Tests need an empty PostgreSQL database:

```bash
cd backend
TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/datahub_test python -m pytest
```

## Privacy (DPDP groundwork)

- **Notice and consent:** everyone must accept the privacy notice (text in `backend/app/privacy.py`, version `NOTICE_VERSION`) after signing in; changing the version asks everyone again. Acceptances and withdrawals are stored in `consent_records`.
- **My data:** Settings, Privacy and data: read the notice and download everything held about you. Deletion, withdrawal of consent and complaints go through an administrator (there is no request form).
- **Clean-up, daily:** read notifications after 90 days, all notifications after 180, accounts deactivated for 365 days are erased (`RETENTION_*` settings). Set `GRIEVANCE_EMAIL` to show a complaints address in the notice.
- Have a lawyer review the notice wording before real data is stored.
- **Common contacts controls:** emails and phone numbers are masked in the list; people who can upload to a project (and managers and administrators) can show them, and each reveal is written to the audit log. Search only matches email and phone for people who may show them. Administrators can remove a person from Common contacts for good (only scrambled fingerprints are kept, made with `SECRET_KEY`, so changing that key makes removals stop matching); erasing an account does the same.

## The assistant

A chat button on every page, which can be dragged anywhere. It answers questions about the projects, files,
documents, master sheets, members and activity that the signed-in person can see, using a model on Amazon Bedrock.
Voice uses the browser's own speech recognition and speech (not available in Firefox).

- Every lookup runs as that person, through the same permission checks as the screens. It can only read.
- **Sent to the AI:** the question, the recent chat, and whatever data the answer needs (rows, document text,
  names, activity). Email addresses and phone numbers are always hidden first, also for administrators.
- Every question is written to the audit log. The chat itself is not stored.

To turn it on, on a server running in AWS:

1. In the Bedrock console, region Mumbai, enable a model that supports tool use. To keep processing in India,
   use its **India** inference profile and copy that profile's ID.
2. Give the server's role permission to call it:

   ```json
   {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "bedrock:InvokeModel",
     "Resource": ["arn:aws:bedrock:*::foundation-model/*", "arn:aws:bedrock:*:*:inference-profile/*"]}]}
   ```

3. Set `ASK_ENABLED=true` and `ASK_MODEL_ID=<the ID>`, then restart.
