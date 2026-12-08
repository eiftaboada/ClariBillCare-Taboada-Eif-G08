# ClariBill Care

Full-stack Django (templates for the frontend) with a PostgreSQL / Supabase database.

## Core feature: Billing management and itemized billing
Billing staff prepare itemized hospital bills; patients view their own bills grouped by charge category and see their payment history.

**Billing staff** (`/staff/...`)
- **Patient records** – create, search, edit and delete hospital patient records (`/staff/patients/`). A record exists before the patient registers.
- **Bills** – create a draft bill for a patient, edit its dates, add / edit / remove charges (each in a charge category), then **issue** it (needs at least one item). Draft bills can be deleted; issued bills can only be **voided** with a reason (`/staff/bills/`).
- **Payments** – record a payment against an issued or partially paid bill, or void a mistaken payment with a reason. The bill becomes *Partially paid* or *Paid* automatically.
- Totals are recalculated automatically whenever an item is added, changed or removed.

**Patients** (`/my/...`)
- **My Bills** – only their own bills, never drafts; items grouped by category with subtotals (`/my/bills/`).
- **Payment History** – their recorded payments (`/my/payments/`).
- Patients have read-only access to billing data. Opening another patient's bill returns 404.

**Relationships** (follow the SDD ERD): `Patient` 1–1 `User` (linked at registration), `Patient` 1–* `Bill`, `Bill` 1–* `BillItem`, `ChargeCategory` 1–* `BillItem`, `Bill` 1–* `Payment`, and `User` (staff) 1–* `Bill` / `Payment` as `created_by` / `recorded_by`.

**Business rules enforced:** BR-03/04 (registration needs a matching, unlinked patient record), BR-09/10/13 (patient visibility, read-only, drafts hidden), BR-12 (unique bill number), BR-14 (issue needs an item), BR-15/16/17 (category, quantity > 0, price >= 0, auto totals), BR-18 (date order), BR-19 (issued bills can only be voided, with a reason), BR-21 to BR-25 (payment rules and status), plus database CHECK constraints.

Implemented in this increment: published bill explanations, patient inquiries and disputes with staff responses, in-app notifications, and a staff audit-trail screen. See the feature section below.

## Account Feature
- **Registration** – `/register/` with required fields, valid/unique email, unique username, matching passwords, hashed passwords (Django auth) and success/error messages. The patient must enter the hospital patient number and birth date of an existing patient record that has no account yet.
- **Login / Logout** – `/login/`, `/logout/` (POST). Invalid credentials show an error. Protected pages redirect logged-out users to the login page.
- **Role-based dashboards** – **Patient** (`/dashboard/patient/`) and **Billing Staff** (`/dashboard/staff/`). `/dashboard/` sends each user to their own dashboard; opening the other role's dashboard returns 403. Both dashboards show live billing figures and links to the billing feature.
- **Profile** – `/profile/` and `/profile/edit/` (name, email, contact number, profile photo). Users can only see and edit their own profile.

## Setup
```bash
python -m venv venv
venv\Scripts\activate            # Windows   (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env           # macOS/Linux: cp .env.example .env  -> then fill in your values
```
Create the database in PostgreSQL (or use your Supabase connection details in `.env`; set `DB_SSLMODE=require` for Supabase), then:
```bash
python manage.py migrate          # also creates the 5 default charge categories
python manage.py createsuperuser   # superusers are created as Billing Staff
python manage.py runserver
```
Open http://127.0.0.1:8000/ . Run the tests with `python manage.py test`.

### Trying the feature
1. Log in as the billing staff account, open **Patients** and create a patient record (note the patient number and birth date).
2. Open **Bills**, create a bill for that patient, add charges, then **Issue** it.
3. Register a patient account at `/register/` using that patient number and birth date, then log in to see the bill under **My Bills**.
4. As staff, **Record payment** on the bill and watch the status change; the patient sees it under **Payments**.

Public registration always creates **Patient** accounts. Billing Staff accounts are created with `createsuperuser`.

## Database migrations
Migrations are committed in each app's `migrations/` folder. After pulling new code, run `python manage.py migrate`.
If your database already contains the tables from an earlier setup, run `python manage.py migrate --fake-initial` instead.




## Documentation

- [PD2 Completion Report](docs/ClariBillCare-Taboada-Eif-G08-PD2.pdf)
- [PD3 Hardening Report](docs/ClariBillCare-Taboada-Eif-G08-PD3.pdf)

## PD3 hardening updates: PD2 issues

### ISS-01 — Authorized billing staff registration
The registration form supports Patient and Billing Staff account types. Patient registration still requires a matching, unlinked hospital patient record and birth date. Billing Staff registration requires the `STAFF_REGISTRATION_CODE` secret in `.env`; the code is checked server-side using a constant-time comparison. Never commit or share the code. If it is not configured, public staff registration is denied. Set a strong random code and share it only through a secure channel with authorized staff.

### ISS-02 — Production profile photo storage
Profile photos use Supabase Storage through its S3-compatible API when all `SUPABASE_S3_*` settings are configured. Create a bucket in Supabase Storage, create an S3 access key, and set the endpoint, bucket, region, access key, secret key, and public media URL base in `.env`. Configure the bucket's read policy appropriately for profile photos. Do not expose the S3 secret key or service-role credentials. Without these settings, Django uses local filesystem storage for development; local media is not a production hosting solution.

After updating dependencies:
```bash
pip install -r requirements.txt
python manage.py test
```

### Required secret rotation
If real database credentials were ever committed in `.env.example` or pushed to a public repository, rotate the database password immediately in Supabase and update the local `.env`. `.env.example` must contain placeholders only.


## Patient understanding and support increment
- **Bill explanations** – billing staff can publish plain-language explanations for a bill or a specific charge from the staff bill detail screen. Patients see published explanations at `/my/explanations/`.
- **Inquiries and disputes** – patients submit a question or dispute against one of their visible bills at `/my/billing-cases/`. Billing staff review and respond at `/staff/billing-cases/`; status can be moved to In review, Resolved, or Closed.
- **Notifications** – in-app notifications are created when staff publish an explanation or respond to a patient case. Each signed-in user sees only their own notifications at `/notifications/`.
- **Audit trail** – staff can view recorded explanation publication and patient-case submission/response events at `/staff/audit-trail/`. This is an initial audit scope, not yet a comprehensive immutable log of every bill/payment/profile action.
- **Database** – run `python manage.py migrate` to create the new support tables.
