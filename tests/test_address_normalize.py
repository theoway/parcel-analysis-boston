"""Local address parsing used by absentee and adjacent-lot checks.

libpostal is optional. These tests lock the fallback normalizer: house
numbers, street keys, suffix aliases, and the three absentee outcomes.
"""

from __future__ import annotations

import unittest

import helpers
from address_normalize import (
    AddressParts,
    STREET_ALIASES,
    SUFFIX_TOKENS,
    adjacent_dwelling,
    analyze_absentee_normalized,
    apply_suffix_map,
    clean_raw,
    parse_components,
    postal_available,
    primary_house_number,
    same_dwelling,
    street_key,
)

SUFFIX = {
    "ST": "ST",
    "STREET": "ST",
    "AVE": "AVE",
    "AVENUE": "AVE",
    "AV": "AVE",
    "RD": "RD",
    "ROAD": "RD",
    "BLVD": "BLVD",
    "BOULEVARD": "BLVD",
    "PKWY": "PKWY",
    "PARKWAY": "PKWY",
    "TER": "TER",
    "TERRACE": "TER",
    "TE": "TE",
    "PL": "PL",
    "PLACE": "PL",
    "DR": "DR",
    "DRIVE": "DR",
    "LN": "LN",
    "LANE": "LN",
    "CT": "CT",
    "COURT": "CT",
    "CIR": "CIR",
    "CIRCLE": "CIR",
}


class CleanRawTests(unittest.TestCase):
    def test_none_and_blank(self):
        self.assertEqual(clean_raw(None), "")
        self.assertEqual(clean_raw(""), "")
        self.assertEqual(clean_raw("   "), "")

    def test_uppercases_and_collapses_whitespace(self):
        self.assertEqual(clean_raw("  10   oak   st "), "10 OAK ST")

    def test_strips_trailing_ampersand(self):
        self.assertEqual(clean_raw("OAK ST &"), "OAK ST")
        self.assertEqual(clean_raw("OAK ST &&"), "OAK ST")
        self.assertEqual(clean_raw("OAK & PINE"), "OAK PINE")

    def test_drops_hash_and_everything_after_it(self):
        self.assertEqual(clean_raw("10 OAK ST #2"), "10 OAK ST")
        self.assertEqual(clean_raw("10 OAK # UNIT 4"), "10 OAK")

    def test_closes_hyphen_gaps_in_ranges(self):
        self.assertEqual(clean_raw("10- 12 OAK ST"), "10-12 OAK ST")
        self.assertEqual(clean_raw("10 -12 OAK ST"), "10-12 OAK ST")
        self.assertEqual(clean_raw("10 - 12 OAK"), "10-12 OAK")

    def test_dots_become_spaces(self):
        self.assertEqual(clean_raw("MT. VERNON ST."), "MT VERNON ST")

    def test_non_string_values_are_stringified(self):
        self.assertEqual(clean_raw(110), "110")


class HouseNumberTests(unittest.TestCase):
    def test_simple_leading_number(self):
        self.assertEqual(primary_house_number("10 OAK ST"), 10)
        self.assertEqual(primary_house_number("  37 OAK ST"), 37)

    def test_letter_suffix_keeps_the_digits(self):
        self.assertEqual(primary_house_number("37R OAK ST"), 37)
        self.assertEqual(primary_house_number("12A MAIN ST"), 12)

    def test_hyphen_range_uses_the_first_number(self):
        self.assertEqual(primary_house_number("6-8 OAK ST"), 6)
        self.assertEqual(primary_house_number("47-49 DORCHESTER AVE"), 47)

    def test_spaced_multi_number_uses_the_first_number(self):
        self.assertEqual(primary_house_number("6 8 OAK ST"), 6)

    def test_leading_junk_hyphen(self):
        self.assertEqual(primary_house_number("-325 WASHINGTON ST"), 325)

    def test_zip_on_the_street_line_is_not_a_house_number(self):
        # Assessor rows sometimes lack a site number. The trailing ZIP must
        # not be read as the house id (02125 -> 2125 was the old bug).
        self.assertIsNone(
            primary_house_number(" DACIA ST, DORCHESTER, MA 02125")
        )
        self.assertIsNone(
            primary_house_number("OAK ST DORCHESTER MA 02125")
        )
        self.assertEqual(
            primary_house_number("10 OAK ST MA 02125"),
            10,
        )

    def test_city_name_without_a_comma_is_stripped_before_the_search(self):
        self.assertIsNone(primary_house_number("ELM ST, HYDE PARK, MA 02136"))
        self.assertIsNone(primary_house_number("ELM ST EAST BOSTON MA 02128"))
        self.assertEqual(primary_house_number("8 ELM ST, ROXBURY, MA 02119"), 8)

    def test_empty_and_non_numeric(self):
        self.assertIsNone(primary_house_number(""))
        self.assertIsNone(primary_house_number("OAK STREET"))
        self.assertIsNone(primary_house_number(None))

    def test_only_the_text_before_the_first_comma_is_searched(self):
        self.assertEqual(primary_house_number("22 PINE ST, UNIT 9, 02124"), 22)


class StreetKeyTests(unittest.TestCase):
    def test_suffix_tokens_are_the_ones_stripped_from_keys(self):
        self.assertIn("STREET", SUFFIX_TOKENS)
        self.assertIn("AVENUE", SUFFIX_TOKENS)
        self.assertNotIn("PARK", SUFFIX_TOKENS)
        self.assertNotIn("PK", SUFFIX_TOKENS)

    def test_directional_and_mount_aliases(self):
        self.assertEqual(STREET_ALIASES["MT"], "MOUNT")
        self.assertEqual(STREET_ALIASES["N"], "NORTH")
        self.assertEqual(STREET_ALIASES["PK"], "PARK")
        self.assertEqual(STREET_ALIASES["BL"], "BLVD")

    def test_apply_suffix_map_rewrites_tokens(self):
        text = apply_suffix_map("10 OAK STREET", SUFFIX)
        self.assertEqual(text, "10 OAK ST")
        text = apply_suffix_map("1 DORCHESTER AVENUE", SUFFIX)
        self.assertEqual(text, "1 DORCHESTER AVE")

    def test_apply_suffix_map_applies_street_aliases_first(self):
        self.assertEqual(apply_suffix_map("GALLIVAN BL", SUFFIX), "GALLIVAN BLVD")
        self.assertEqual(apply_suffix_map("N MAIN ST", SUFFIX), "NORTH MAIN ST")

    def test_harbor_view_matches_harborview(self):
        self.assertEqual(street_key("HARBOR VIEW", SUFFIX), "HARBORVIEW")
        self.assertEqual(street_key("HARBORVIEW", SUFFIX), "HARBORVIEW")

    def test_trailing_street_type_is_stripped_when_a_name_remains(self):
        self.assertEqual(street_key("OAK STREET", SUFFIX), "OAK")
        self.assertEqual(street_key("OAK ST", SUFFIX), "OAK")
        self.assertEqual(street_key("DORCHESTER AVE", SUFFIX), "DORCHESTER")

    def test_parkway_street_keeps_parkway(self):
        # The trailing street type is removed only while a name token remains,
        # so "PARKWAY ST" keeps PARKWAY instead of collapsing to nothing.
        # An empty suffix map leaves PARKWAY as a name rather than rewriting
        # it to the PKWY token, which is itself a street type.
        self.assertEqual(street_key("PARKWAY ST", {}), "PARKWAY")
        self.assertNotEqual(street_key("PARKWAY ST", {}), street_key("ST", {}))

    def test_elm_hill_park_aliases_pk(self):
        self.assertEqual(street_key("ELM HILL PK", SUFFIX), "ELMHILLPARK")
        self.assertEqual(street_key("ELM HILL PARK", SUFFIX), "ELMHILLPARK")

    def test_unit_tokens_are_dropped(self):
        self.assertEqual(street_key("OAK APT", SUFFIX), "OAK")
        self.assertEqual(street_key("OAK UNIT", SUFFIX), "OAK")

    def test_empty_road(self):
        self.assertEqual(street_key("", SUFFIX), "")
        self.assertEqual(street_key("ST", SUFFIX), "ST")


class ParseComponentTests(unittest.TestCase):
    def test_postal_flag_is_a_bool(self):
        self.assertIsInstance(postal_available(), bool)

    def test_parses_house_and_street_without_postal(self):
        parts = parse_components("10 OAK STREET, DORCHESTER, MA 02124", SUFFIX)
        self.assertIsInstance(parts, AddressParts)
        self.assertEqual(parts.house_number, 10)
        self.assertEqual(parts.street_key, "OAK")
        self.assertIn("OAK", parts.road)
        if not postal_available():
            self.assertFalse(parts.used_postal)

    def test_none_input(self):
        parts = parse_components(None, SUFFIX)
        self.assertEqual(parts.raw, "")
        self.assertEqual(parts.cleaned, "")
        self.assertIsNone(parts.house_number)
        self.assertEqual(parts.street_key, "")

    def test_range_address(self):
        parts = parse_components("6-8 BAYFORD AVE", SUFFIX)
        self.assertEqual(parts.house_number, 6)
        self.assertEqual(parts.street_key, "BAYFORD")

    def test_mount_vernon_alias(self):
        parts = parse_components("18 MT VERNON ST", SUFFIX)
        self.assertEqual(parts.house_number, 18)
        self.assertEqual(parts.street_key, "MOUNTVERNON")

    def test_city_is_not_part_of_the_street_key(self):
        parts = parse_components("44 GLENWICK ST, EAST BOSTON, MA 02128", SUFFIX)
        self.assertEqual(parts.house_number, 44)
        self.assertEqual(parts.street_key, "GLENWICK")
        self.assertNotIn("BOSTON", parts.street_key)
        self.assertNotIn("02128", parts.street_key)

    def test_hyde_park_city_is_not_rewritten_into_the_street(self):
        parts = parse_components("9 FAIRMOUNT AVE, HYDE PARK, MA 02136", SUFFIX)
        self.assertEqual(parts.street_key, "FAIRMOUNT")

    def test_real_settings_suffix_map_accepts_avenue_aliases(self):
        suffix_map = helpers.load_config().suffix_map
        self.assertEqual(suffix_map.get("AV"), "AVE")
        self.assertEqual(suffix_map.get("STREET"), "ST")
        left = parse_components("100 BLUE HILL AVENUE", suffix_map)
        right = parse_components("100 BLUE HILL AV", suffix_map)
        self.assertEqual(left.street_key, right.street_key)
        self.assertEqual(left.street_key, "BLUEHILL")


class DwellingCompareTests(unittest.TestCase):
    def _parts(self, text: str) -> AddressParts:
        return parse_components(text, SUFFIX)

    def test_same_dwelling_ignores_suffix_spelling(self):
        prop = self._parts("10 OAK STREET")
        mail = self._parts("10 OAK ST")
        self.assertTrue(same_dwelling(prop, mail))

    def test_same_dwelling_requires_both_house_numbers(self):
        prop = self._parts("OAK ST")
        mail = self._parts("10 OAK ST")
        self.assertFalse(same_dwelling(prop, mail))
        self.assertFalse(same_dwelling(mail, prop))

    def test_same_dwelling_rejects_different_numbers_or_streets(self):
        self.assertFalse(
            same_dwelling(self._parts("10 OAK ST"), self._parts("12 OAK ST"))
        )
        self.assertFalse(
            same_dwelling(self._parts("10 OAK ST"), self._parts("10 PINE ST"))
        )

    def test_same_dwelling_rejects_empty_street_keys(self):
        blank = AddressParts("", "", 10, "", "", False)
        numbered = self._parts("10 OAK ST")
        self.assertFalse(same_dwelling(blank, numbered))

    def test_adjacent_within_delta(self):
        prop = self._parts("10 OAK ST")
        mail = self._parts("18 OAK ST")
        self.assertTrue(adjacent_dwelling(prop, mail, 10))
        self.assertTrue(adjacent_dwelling(prop, mail, 8))
        self.assertFalse(adjacent_dwelling(prop, mail, 7))

    def test_adjacent_is_inclusive_of_the_delta(self):
        prop = self._parts("10 OAK ST")
        mail = self._parts("20 OAK ST")
        self.assertTrue(adjacent_dwelling(prop, mail, 10))
        self.assertFalse(adjacent_dwelling(prop, mail, 9))

    def test_adjacent_requires_the_same_street(self):
        prop = self._parts("10 OAK ST")
        mail = self._parts("12 PINE AVE")
        self.assertFalse(adjacent_dwelling(prop, mail, 10))

    def test_adjacent_requires_both_house_numbers(self):
        prop = self._parts("OAK ST")
        mail = self._parts("10 OAK ST")
        self.assertFalse(adjacent_dwelling(prop, mail, 10))

    def test_same_house_is_adjacent_at_delta_zero(self):
        prop = self._parts("10 OAK ST")
        self.assertTrue(adjacent_dwelling(prop, prop, 0))

    def test_negative_house_difference_uses_absolute_value(self):
        prop = self._parts("40 OAK ST")
        mail = self._parts("32 OAK ST")
        self.assertTrue(adjacent_dwelling(prop, mail, 10))
        self.assertFalse(adjacent_dwelling(prop, mail, 7))


class AbsenteeAnalysisTests(unittest.TestCase):
    def analyze(self, prop: str, mail: str, delta: int = 10):
        return analyze_absentee_normalized(
            prop,
            mail,
            suffix_map=SUFFIX,
            adjacent_delta=delta,
        )

    def test_missing_mail_is_not_absentee(self):
        clean, adjacent, notes = self.analyze("10 OAK ST", "")
        self.assertFalse(clean)
        self.assertFalse(adjacent)
        self.assertEqual(notes, ["mail_missing"])
        clean, adjacent, notes = self.analyze("10 OAK ST", None)
        self.assertEqual(notes, ["mail_missing"])

    def test_owner_occupied_same_street_address(self):
        clean, adjacent, notes = self.analyze("10 OAK STREET", "10 OAK ST")
        self.assertFalse(clean)
        self.assertFalse(adjacent)
        self.assertTrue(any(n.startswith("owner_occupied_same_street_address") for n in notes))

    def test_suffix_and_city_do_not_make_a_resident_look_absent(self):
        clean, adjacent, _notes = self.analyze(
            "64 GLENWICK STREET, EAST BOSTON, MA 02128",
            "64 GLENWICK ST",
        )
        self.assertFalse(clean)
        self.assertFalse(adjacent)

    def test_adjacent_lot_within_configured_delta(self):
        clean, adjacent, notes = self.analyze("10 OAK ST", "16 OAK STREET", delta=10)
        self.assertFalse(clean)
        self.assertTrue(adjacent)
        self.assertTrue(any(n.startswith("adjacent-lot owner") for n in notes))
        self.assertTrue(any("±10" in n for n in notes))

    def test_house_just_outside_the_delta_is_clean_absentee(self):
        clean, adjacent, notes = self.analyze("10 OAK ST", "21 OAK ST", delta=10)
        self.assertTrue(clean)
        self.assertFalse(adjacent)
        self.assertTrue(any(n.startswith("clean_absentee:mail_elsewhere") for n in notes))

    def test_different_street_is_clean_absentee(self):
        clean, adjacent, notes = self.analyze(
            "10 OAK ST, DORCHESTER, MA 02124",
            "99 PINE AVE, QUINCY, MA 02169",
        )
        self.assertTrue(clean)
        self.assertFalse(adjacent)
        self.assertTrue(any("mail_elsewhere" in n for n in notes))

    def test_po_box_is_clean_absentee(self):
        clean, adjacent, notes = self.analyze("10 OAK ST", "PO BOX 120")
        self.assertTrue(clean)
        self.assertFalse(adjacent)
        self.assertIn("clean_absentee:PO_BOX", notes)

    def test_spaced_p_o_box_is_clean_absentee(self):
        clean, adjacent, notes = self.analyze("10 OAK ST", "P O BOX 9")
        self.assertTrue(clean)
        self.assertFalse(adjacent)
        self.assertIn("clean_absentee:PO_BOX", notes)

    def test_po_box_wins_over_a_street_that_does_not_match(self):
        # The mail line has no house/street match, and it contains PO BOX.
        clean, adjacent, notes = self.analyze("10 OAK ST", "PO BOX 5, BOSTON MA")
        self.assertTrue(clean)
        self.assertFalse(adjacent)
        self.assertIn("clean_absentee:PO_BOX", notes)

    def test_notes_record_local_norm_when_postal_is_absent(self):
        _clean, _adjacent, notes = self.analyze("10 OAK ST", "40 PINE RD")
        if not postal_available():
            self.assertTrue(any(n.endswith("local_norm") for n in notes))

    def test_property_without_a_house_number_is_mail_elsewhere(self):
        clean, adjacent, notes = self.analyze(
            "OAK ST, DORCHESTER, MA 02125",
            "10 PINE AVE",
        )
        self.assertTrue(clean)
        self.assertFalse(adjacent)
        self.assertTrue(any("mail_elsewhere" in n for n in notes))

    def test_delta_from_settings_is_what_the_pipeline_passes(self):
        pipe = helpers.load_pipeline()
        props = {
            "FULL_ADDRESS": "100 BLUE HILL AVE, DORCHESTER, MA 02124",
            "MAIL_STREET_ADDRESS": "108 BLUE HILL AVENUE",
        }
        clean, adjacent, notes = pipe.analyze_absentee(props)
        self.assertFalse(clean)
        self.assertTrue(adjacent)
        delta = int(pipe.thr["adjacent_house_number_delta"])
        self.assertEqual(delta, 10)
        self.assertTrue(any(f"±{delta}" in n for n in notes))

    def test_pipeline_owner_occupied_on_avenue_alias(self):
        pipe = helpers.load_pipeline()
        props = {
            "FULL_ADDRESS": "100 BLUE HILL AV, MATTAPAN, MA 02126",
            "MAIL_STREET_ADDRESS": "100 BLUE HILL AVENUE",
        }
        clean, adjacent, notes = pipe.analyze_absentee(props)
        self.assertFalse(clean)
        self.assertFalse(adjacent)
        self.assertTrue(any("owner_occupied" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
