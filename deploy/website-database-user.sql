-- Run this on a production database as an administrator, before real charges.
-- Pick a new password at the server. Do not commit that password.
--
-- Local Docker uses one database user so the project is easy to start.
-- That user owns the tables, so this file is for the live database, not for
-- the first afternoon on your laptop.

CREATE ROLE shop_website LOGIN PASSWORD 'replace-this-password';

GRANT USAGE ON SCHEMA public TO shop_website;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO shop_website;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO shop_website;

REVOKE DELETE ON TABLE
    shop_payment,
    shop_auditlog,
    shop_datarights,
    shop_inventorymovement
FROM shop_website;
