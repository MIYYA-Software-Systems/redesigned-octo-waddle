from django.db import migrations

PUBLISH_FUNCTION = """
CREATE OR REPLACE FUNCTION shop_referencefilter_publish_check()
RETURNS trigger AS $$
DECLARE
    rights_ok boolean;
BEGIN
    IF NEW.status = 'published' THEN
        SELECT EXISTS (
            SELECT 1
            FROM shop_datarights AS rights
            JOIN shop_partnumber AS part ON part.id = NEW.part_number_id
            WHERE rights.id = NEW.data_rights_id
              AND rights.brand_id = part.brand_id
              AND rights.mode = 'store'
              AND rights.allows_identity = true
              AND rights.starts_on <= CURRENT_DATE
              AND (rights.ends_on IS NULL OR rights.ends_on >= CURRENT_DATE)
        ) INTO rights_ok;
        IF NOT rights_ok THEN
            RAISE EXCEPTION 'published manufacturer record requires an in-force store rights row for the same brand'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

PRODUCT_FUNCTION = """
CREATE OR REPLACE FUNCTION shop_product_active_check()
RETURNS trigger AS $$
DECLARE
    record_ok boolean;
BEGIN
    IF NEW.status = 'active' THEN
        SELECT EXISTS (
            SELECT 1
            FROM shop_referencefilter AS record
            JOIN shop_partnumber AS part ON part.id = record.part_number_id
            WHERE part.id = NEW.primary_part_number_id
              AND record.status = 'published'
              AND part.brand_id = NEW.brand_id
        ) INTO record_ok;
        IF NOT record_ok THEN
            RAISE EXCEPTION 'active product requires a published manufacturer record for its part number'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

FORWARD = f"""
{PUBLISH_FUNCTION}
DROP TRIGGER IF EXISTS shop_referencefilter_publish_rights ON shop_referencefilter;
CREATE TRIGGER shop_referencefilter_publish_rights
BEFORE INSERT OR UPDATE ON shop_referencefilter
FOR EACH ROW EXECUTE FUNCTION shop_referencefilter_publish_check();

{PRODUCT_FUNCTION}
DROP TRIGGER IF EXISTS shop_product_active_requires_published ON shop_product;
CREATE TRIGGER shop_product_active_requires_published
BEFORE INSERT OR UPDATE ON shop_product
FOR EACH ROW EXECUTE FUNCTION shop_product_active_check();
"""

BACKWARD = """
DROP TRIGGER IF EXISTS shop_referencefilter_publish_rights ON shop_referencefilter;
DROP TRIGGER IF EXISTS shop_product_active_requires_published ON shop_product;
DROP FUNCTION IF EXISTS shop_referencefilter_publish_check();
DROP FUNCTION IF EXISTS shop_product_active_check();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("shop", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
