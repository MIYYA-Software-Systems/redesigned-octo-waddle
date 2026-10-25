# Quality Diesel Parts

This is a small shop for heavy-duty diesel filters, plus a lookup for the number printed on a filter. It is one Django application and one PostgreSQL database. The pages are built by the server. There is no separate frontend and no second database.

The filters you can search in a fresh install are **sample data**. The brand is Samplebox Filters and the numbers are SB-1001 and SB-2204. They are invented. This project does not copy Baldwin, Donaldson, Fleetguard, or any other real catalog. A real manufacturer number says **not on file** until there is a rights row that allows it.

Customers pay on Stripe's page when test keys are set. This application never asks for a card number. If the Stripe keys are missing, checkout still saves the order and says that card checkout is not configured.

This version does not show cross-references, fitment guesses, refunds, or purchase orders.

## What you need

- Python 3.12
- Docker, so PostgreSQL can start with one command

## 1. Start the database

From this folder:

```bash
cp .env.example .env
docker compose up -d
```

Wait until the database is ready. You can check with:

```bash
docker compose ps
```

The status should say healthy. The database listens on port 5432. The local password in `.env.example` is only for this Docker database on your computer. Do not use it for a public site.

## 2. Install the application

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 3. Create the tables

```bash
python manage.py migrate
```

Migrate means Django creates the tables in PostgreSQL.

## 4. Load the sample filters

```bash
python manage.py seed_sample
```

This adds the invented Samplebox filters, a price, and stock at the location named main. It also adds the starter brand names as labels only. It does not load their catalogs.

## 5. Create a staff user

```bash
python manage.py create_staff --email you@example.com
```

The command asks for a password. It then prints an authenticator secret. Add that secret to an authenticator app (the same kind of app that makes 6-digit codes for banks). Staff sign-in needs the password and the current code.

You can pass `--password` instead of typing it. That puts the password in your shell history, so typing it is safer.

## 6. Run the site

```bash
python manage.py runserver
```

Open http://127.0.0.1:8000/

Search for `SB-1001`, add it to the cart, and place an order. With no Stripe keys, the order is saved as waiting for payment and the parts are held for 30 minutes. Nothing is charged.

To send the confirmation email after a paid order, run:

```bash
python manage.py work_jobs
```

In development the email is printed in that terminal. You do not need a paid email account. The same command releases holds that have passed 30 minutes. On a live server, run it every few minutes.

Staff pages are at http://127.0.0.1:8000/staff/login/

A shopping session cannot open them. After an order is paid, staff can type a carrier and a tracking number.

## 7. Run the tests

The tests use PostgreSQL. They do not use SQLite.

```bash
python manage.py test
```

Leave Docker running while you do this. Django creates a separate test database and deletes it at the end.

## Stripe test mode

Put test keys in `.env`, not in the code:

```text
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
```

Restart `runserver` after you change `.env`. A key that starts with `sk_live_` is refused. This copy of the shop does not start a live charge.

The order is saved before Stripe is called. Stripe's success page coming back to this site does not mark the order paid. Only a webhook with a valid signature does that, and only when the amount matches the order total.

For local webhooks, Stripe's CLI can forward events to `http://127.0.0.1:8000/stripe/webhook/`. That is optional until you have test keys.

## Money, shipping, and tax

Prices are whole cents. `$24.95` is stored as `2495`. The shop is US dollars only.

Flat shipping is `shipping_cents` on the shop settings row. It starts at 0. Tax starts at 0 because no ship-from state is set. This application does not contain a tax table. Set those numbers yourself when you know them. Do not invent a street address in the code.

## Cookies on a public site

On your laptop the site is plain HTTP, so the session cookie is **HttpOnly** and **SameSite=Lax**, but not **Secure**. Browsers drop a Secure cookie on `http://` pages, which would log you out immediately.

Before the site is on the public internet, set this in the host's environment:

```text
SHOP_COOKIE_SECURE=1
SHOP_DEBUG=0
```

That turns on:

- Secure session cookie (sent only over HTTPS)
- Secure CSRF cookie
- A redirect from plain HTTP to HTTPS
- HSTS, so the browser refuses plain HTTP the next time

The host must serve HTTPS. Leave `SHOP_COOKIE_SECURE=0` while you use `runserver` on `http://127.0.0.1:8000`.

Staff passwords are stored as a slow hash (Django's PBKDF2). Staff also need a 6-digit authenticator code. The customer order link stores a hash of a random token. The order number by itself does not open the order. The confirmation job holds the raw link only until that email is sent, then clears it.

## What is not in this version

- No equivalents and no "may be equivalent"
- No fitment guesses
- No refunds
- No purchase orders
- No scraping and no import of a real interchange catalog
- No live deploy

Before real charges, use a paid PostgreSQL plan that takes backups, restore one backup onto a separate database, and read a test order. The file `deploy/website-database-user.sql` is the restricted database login for that live database. The local Docker user is allowed to own the tables so the first setup stays simple.
