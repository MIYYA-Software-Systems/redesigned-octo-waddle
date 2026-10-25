"""Adapters this shop is allowed to call.

Real manufacturer sites whose public terms forbid redisplay are named here so
they cannot be selected. Nothing in this file is a copy of their catalogs.
The only live fixture is an invented sample number, used to prove a live-only
answer is not written into the database.
"""

from django.core.exceptions import ValidationError

# Public terms forbid storing or redisplaying these sources. Unclear public
# terms are not treated as a yes. None of these can be selected.
FORBIDDEN_ADAPTERS = {
    "cummins_parts": "Cummins public terms forbid reproducing the information or displaying it on another website.",
    "fleetguard_catalog": "Cummins public terms, which cover Fleetguard on that site, forbid displaying the information on another website.",
    "donaldson_shop": "Donaldson terms forbid storing or republishing website material.",
    "baldwin_cross_reference": "Baldwin cross-reference catalogs are copyrighted publications. This shop does not copy them.",
    "parker_cross_reference": "No license to store or redisplay Parker Cross Reference results is on file.",
    "racor_parfit": "Parker Racor forbids use of ParFit information without prior approval.",
    "wix_lookup": "Wix terms forbid copying or republishing the catalog for a commercial purpose.",
    "mann_filter_catalog": "No license to store or redisplay the MANN-FILTER catalog is on file.",
    "cat_parts": "Caterpillar forbids copying, storing, or transmitting site content for a commercial purpose without consent.",
    "luberfiner_lookup": "Luber-finer terms prohibit reproduction and republication of site content.",
    "hastings_catalog": "No license to store or redisplay a Hastings catalog is on file.",
    "deere_parts": "No license to store or redisplay the John Deere parts catalog is on file.",
    "paccar_ecat": "No public license to store or redisplay PACCAR catalog data is on file.",
    "volvo_parts": "No license to store or redisplay Volvo or Mack parts data is on file.",
    "detroit_parts": "No license to store or redisplay Detroit parts data is on file.",
    "international_catalog": "Navistar forbids reproducing the catalog without prior written consent.",
    "komatsu_parts": "Komatsu terms forbid copying that content onto another website.",
    "showmetheparts": "No contract is on file for this aggregator.",
    "whi_nexpart": "The public WHI license does not allow this shop to load that catalog into its database.",
    "partstech": "PartsTech is not a license to keep an industry-wide copy.",
}

SELECTABLE_MODES = {
    "shelf_sample": {"store"},
    "sample_live": {"live_only"},
}

SAMPLE_LIVE_NORMALIZED = "SAMPLELIVE1"
SAMPLE_LIVE_RAW = "SLIVE-1"


def assert_adapter_selectable(adapter_name, mode):
    reason = FORBIDDEN_ADAPTERS.get(adapter_name)
    if reason:
        raise ValidationError(reason)
    allowed = SELECTABLE_MODES.get(adapter_name)
    if allowed is None:
        raise ValidationError(
            "That adapter cannot be selected. This shop does not scrape websites and does not load every manufacturer."
        )
    if mode not in allowed:
        raise ValidationError("That rights mode is not allowed for this adapter.")


def live_fixture(adapter_name, normalized, brand_name):
    """Return one invented live answer, or None. This function does not write rows."""
    if adapter_name != "sample_live":
        return None
    if normalized != SAMPLE_LIVE_NORMALIZED:
        return None
    return {
        "brand_name": brand_name,
        "raw_number": SAMPLE_LIVE_RAW,
        "filter_type": "oil",
        "source_line": "Asked Sample Live just now. We are not keeping a copy.",
    }
