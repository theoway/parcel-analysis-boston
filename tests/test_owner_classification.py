"""Owner-type keywords: Institutional, then Trust-Estate, then Investor."""

from __future__ import annotations

import unittest

import helpers
from scoring_pipeline import classify_owner, normalize_text


class NormalizeTests(unittest.TestCase):
    def test_none_and_whitespace(self):
        self.assertEqual(normalize_text(None), "")
        self.assertEqual(normalize_text("   "), "")
        self.assertEqual(normalize_text("jane   doe"), "JANE DOE")

    def test_non_string(self):
        self.assertEqual(normalize_text(12), "12")


class ClassifyOrderTests(unittest.TestCase):
    def setUp(self):
        self.keywords = helpers.load_config().owner_keywords

    def classify(self, name: str) -> str:
        return classify_owner(name, self.keywords)

    def test_blank_name_is_an_individual(self):
        self.assertEqual(self.classify(""), "Individual")
        self.assertEqual(self.classify("   "), "Individual")
        self.assertEqual(classify_owner(None, self.keywords), "Individual")

    def test_plain_person(self):
        self.assertEqual(self.classify("JANE Q DOE"), "Individual")
        self.assertEqual(self.classify("BOWDEN MARION L"), "Individual")

    def test_word_match_does_not_fire_inside_another_word(self):
        # INC, CO, and LP are word matches. They must not hit lookalikes.
        self.assertEqual(self.classify("VINCENT MARLOW"), "Individual")
        self.assertEqual(self.classify("COOPER ANNA"), "Individual")
        self.assertEqual(self.classify("ALPHA BETA"), "Individual")
        self.assertEqual(self.classify("PHILIP NORTON"), "Individual")

    def test_institutional_beats_trust_and_investor_words(self):
        self.assertEqual(
            self.classify("CITY OF BOSTON TRUSTEES LLC"),
            "Institutional",
        )
        self.assertEqual(self.classify("THE CHURCH OF ST MARY LLC"), "Institutional")

    def test_trust_beats_investor_words_in_the_same_name(self):
        # ESTATE is a trust keyword and is also a substring of REAL ESTATE.
        self.assertEqual(self.classify("ACME REAL ESTATE LLC"), "Trust-Estate")
        self.assertEqual(self.classify("DOE FAMILY TRUST"), "Trust-Estate")
        self.assertEqual(self.classify("64 HORACE STREET NOMINEE TRUST"), "Trust-Estate")

    def test_investor_entities(self):
        self.assertEqual(self.classify("PINE HILL LLC"), "Investor")
        self.assertEqual(self.classify("PINE HILL L.L.C."), "Investor")
        self.assertEqual(self.classify("HARBOR VIEW LLP"), "Investor")
        self.assertEqual(self.classify("HARBOR VIEW LP"), "Investor")
        self.assertEqual(self.classify("HARBOR VIEW L P"), "Investor")
        self.assertEqual(self.classify("OAK HOLDINGS INC"), "Investor")
        self.assertEqual(self.classify("OAK HOLDINGS INCORPORATED"), "Investor")
        self.assertEqual(self.classify("BLUE HILL CORP"), "Investor")
        self.assertEqual(self.classify("BLUE HILL CORPORATION"), "Investor")
        self.assertEqual(self.classify("MATTAPAN PROPERTIES CO"), "Investor")
        self.assertEqual(self.classify("SOUTH END REALTY"), "Investor")
        self.assertEqual(self.classify("DORCHESTER CAPITAL GROUP"), "Investor")

    def test_each_institutional_keyword(self):
        samples = {
            "CITY OF BOSTON": "CITY OF BOSTON PARKS DEPT",
            "COMMONWEALTH OF MASS": "COMMONWEALTH OF MASS DOT",
            "COMMONWEALTH OF MASSACHUSETTS": "COMMONWEALTH OF MASSACHUSETTS",
            "U.S. GOVERNMENT": "U.S. GOVERNMENT GSA",
            "UNITED STATES": "UNITED STATES POSTAL",
            "BOSTON HOUSING AUTHORITY": "BOSTON HOUSING AUTHORITY",
            "BOS HOUSING AUTHOR": "BOS HOUSING AUTHOR",
            "BOST REDEVELOP AUTH": "BOST REDEVELOP AUTH",
            "METROPOLITAN DIST": "METROPOLITAN DIST COMM",
            "MASSACHUSETTS TURNPIKE": "MASSACHUSETTS TURNPIKE",
            "MASSPORT": "MASSPORT",
            "MBTA": "MBTA",
            "CHURCH": "FIRST CHURCH",
            "SYNAGOGUE": "OHABEI SHALOM SYNAGOGUE",
            "PARISH": "ST PETER PARISH",
            "DIOCESE": "DIOCESE OF BOSTON",
            "ARCHDIOCESE": "ARCHDIOCESE OF BOSTON",
            "TEMPLE": "TEMPLE ISRAEL",
            "MOSQUE": "ISLAMIC MOSQUE",
            "UTILITY": "SOME UTILITY",
            "ELECTRIC": "BOSTON ELECTRIC",
            "GAS COMPANY": "BOSTON GAS COMPANY",
            "VERIZON": "VERIZON NEW ENGLAND",
            "AT&T": "AT&T CORP",
            "COMCAST": "COMCAST",
            "NSTAR": "NSTAR",
            "NATIONAL GRID": "NATIONAL GRID",
            "AUTHORITY": "PORT AUTHORITY",
            "COMMISSION": "HISTORICAL COMMISSION",
            "DEPARTMENT OF": "DEPARTMENT OF PUBLIC WORKS",
        }
        for keyword, phrase in samples.items():
            with self.subTest(keyword=keyword):
                self.assertEqual(self.classify(phrase), "Institutional")
                self.assertIn(
                    keyword,
                    [kw for _t, kw, _m in self.keywords],
                )

    def test_each_trust_keyword(self):
        samples = {
            "TRUST": "SMITH TRUST",
            "TRUSTEE": "SMITH TRUSTEE",
            "ESTATE": "ESTATE OF ASHWICK BALA A",
            "REVOCABLE": "SMITH REVOCABLE",
            "IRREVOCABLE": "SMITH IRREVOCABLE",
            "LIVING TRUST": "SMITH LIVING TRUST",
            "FAMILY TRUST": "GATES FAMILY TRUST",
            "REALTY TRUST": "HORACE REALTY TRUST",
            "NOMINEE TRUST": "HORACE STREET NOMINEE TRUST",
        }
        for keyword, phrase in samples.items():
            with self.subTest(keyword=keyword):
                self.assertEqual(self.classify(phrase), "Trust-Estate")

    def test_each_investor_keyword_that_does_not_contain_estate(self):
        # REAL ESTATE contains the trust keyword ESTATE, so it is classified
        # as Trust-Estate. The rest of the investor list should stay Investor
        # when the phrase is just the keyword padded with a neutral token.
        samples = [
            "LLC",
            "L.L.C.",
            "LLP",
            "LP",
            "L P",
            "INC",
            "INCORPORATED",
            "CORP",
            "CORPORATION",
            "COMPANY",
            "CO",
            "REALTY",
            "INVESTMENT",
            "INVESTMENTS",
            "HOLDINGS",
            "PARTNERS",
            "PARTNERSHIP",
            "PROPERTIES",
            "PROPERTY",
            "DEVELOPMENT",
            "DEVELOPERS",
            "ACQUISITION",
            "CAPITAL",
            "VENTURES",
            "GROUP",
        ]
        for keyword in samples:
            with self.subTest(keyword=keyword):
                self.assertEqual(self.classify(f"ZZZ {keyword} ZZZ"), "Investor")

    def test_real_estate_phrase_is_trust_because_estate_matches_first(self):
        self.assertEqual(self.classify("ZZZ REAL ESTATE ZZZ"), "Trust-Estate")

    def test_match_type_word_versus_contains(self):
        keywords = [
            ("Investor", "LP", "word"),
            ("Investor", "LLC", "contains"),
        ]
        self.assertEqual(classify_owner("FOO LP", keywords), "Investor")
        self.assertEqual(classify_owner("ALPHA", keywords), "Individual")
        self.assertEqual(classify_owner("FOOLLC", keywords), "Investor")
        self.assertEqual(classify_owner("foo lp", keywords), "Investor")

    def test_empty_keyword_table_leaves_everyone_individual(self):
        self.assertEqual(classify_owner("CITY OF BOSTON", []), "Individual")
        self.assertEqual(classify_owner("ACME LLC", []), "Individual")

    def test_unknown_match_type_falls_through_to_contains(self):
        keywords = [("Investor", "WIDGET", "regex")]
        self.assertEqual(classify_owner("ACME WIDGET SHOP", keywords), "Investor")
        self.assertEqual(classify_owner("ACME", keywords), "Individual")

    def test_earlier_owner_type_wins_when_both_could_match(self):
        keywords = [
            ("Institutional", "BOARD", "contains"),
            ("Trust-Estate", "TRUST", "contains"),
            ("Investor", "LLC", "contains"),
        ]
        self.assertEqual(classify_owner("BOARD OF TRUST LLC", keywords), "Institutional")


if __name__ == "__main__":
    unittest.main()
