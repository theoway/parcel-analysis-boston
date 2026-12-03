"""Tier order: start B, promote, trust bump, hold bump, A-gate, then demote."""

from __future__ import annotations

import unittest

import helpers
from scoring_pipeline import (
    bump_tier,
    format_sale_date,
    hold_years,
    is_non_market,
    mailing_line,
    months_between,
    tier_rank,
    to_float,
)

NOW = helpers.NOW


class ScalarHelperTests(unittest.TestCase):
    def test_to_float(self):
        self.assertIsNone(to_float(None))
        self.assertIsNone(to_float(""))
        self.assertIsNone(to_float("nope"))
        self.assertEqual(to_float("12.5"), 12.5)
        self.assertEqual(to_float(3), 3.0)
        self.assertEqual(to_float(0), 0.0)

    def test_format_sale_date(self):
        self.assertIsNone(format_sale_date(None))
        self.assertIsNone(format_sale_date(""))
        self.assertIsNone(format_sale_date(0))
        self.assertIsNone(format_sale_date(0.0))
        self.assertEqual(format_sale_date("2020-01-15T00:00:00"), "2020-01-15")
        self.assertEqual(format_sale_date("2020-01"), "2020-01")
        self.assertEqual(format_sale_date(1609459200000), "2021-01-01")
        self.assertEqual(format_sale_date(1609459200000.0), "2021-01-01")

    def test_months_between(self):
        self.assertIsNone(months_between(None, NOW))
        self.assertIsNone(months_between("", NOW))
        self.assertIsNone(months_between("not-a-date", NOW))
        self.assertIsNone(months_between("2020-01", NOW))
        months = months_between("2026-05-15", NOW)
        self.assertIsNotNone(months)
        self.assertGreater(months, 0)
        self.assertLess(months, 2)
        older = months_between("2016-06-15", NOW)
        self.assertGreater(older, 100)

    def test_hold_years_uses_the_sale_year_only(self):
        self.assertIsNone(hold_years(None, 2026))
        self.assertIsNone(hold_years("", 2026))
        self.assertIsNone(hold_years("abcd-01-01", 2026))
        self.assertEqual(hold_years("2006-12-31", 2026), 20.0)
        self.assertEqual(hold_years("2007-01-01", 2026), 19.0)
        self.assertEqual(hold_years("2020-01", 2026), 6.0)

    def test_non_market_boundaries(self):
        thr = helpers.load_config().thresholds
        self.assertFalse(is_non_market(None, 100000, thr))
        self.assertTrue(is_non_market(999, None, thr))
        self.assertTrue(is_non_market(0, 100000, thr))
        # Price at the cap is not a non-market price by itself.
        self.assertFalse(is_non_market(1000, None, thr))
        self.assertTrue(is_non_market(1000, 10000, thr))
        self.assertTrue(is_non_market(2499, 10000, thr))
        self.assertFalse(is_non_market(2500, 10000, thr))
        self.assertFalse(is_non_market(300000, 400000, thr))
        # A price under the cap is non-market even when assessed value is zero.
        # A price above the cap with a zero assessment is not.
        self.assertTrue(is_non_market(500, 0, thr))
        self.assertFalse(is_non_market(5000, 0, thr))

    def test_tier_rank_and_bump_cap_at_a(self):
        self.assertEqual(tier_rank("C"), 0)
        self.assertEqual(tier_rank("B"), 1)
        self.assertEqual(tier_rank("A"), 2)
        self.assertEqual(tier_rank("nope"), 0)
        self.assertEqual(bump_tier("C"), "B")
        self.assertEqual(bump_tier("B"), "A")
        self.assertEqual(bump_tier("A"), "A")
        self.assertEqual(bump_tier("nope"), "B")

    def test_mailing_line_joins_the_parts_that_exist(self):
        self.assertEqual(
            mailing_line(
                {
                    "MAIL_STREET_ADDRESS": "99 PINE AVE",
                    "MAIL_CITY": "QUINCY",
                    "MAIL_STATE": "MA",
                    "MAIL_ZIP_CODE": "02169",
                }
            ),
            "99 PINE AVE, QUINCY, MA 02169",
        )
        self.assertEqual(mailing_line({"MAIL_STREET_ADDRESS": "99 PINE AVE"}), "99 PINE AVE")
        self.assertEqual(mailing_line({"MAIL_CITY": "QUINCY"}), "QUINCY")
        self.assertEqual(mailing_line({}), "")
        self.assertEqual(
            mailing_line({"MAIL_STATE": "MA", "MAIL_ZIP_CODE": "02169"}),
            "MA 02169",
        )


class ScoreParcelTests(unittest.TestCase):
    def setUp(self):
        self.pipe = helpers.load_pipeline()

    def score(self, **kwargs):
        props = {
            "LAND_SF": 9000,
            "GROSS_AREA": 2000,
            "LU_DESC": "SINGLE FAM DWELLING",
            "TOTAL_VALUE": 500000,
        }
        props.update(kwargs.pop("props", {}))
        params = dict(
            zone="R2",
            lane="R2",
            owner_type="Individual",
            clean_absentee=True,
            adjacent_lot=False,
            sale_date="2018-05-01",
            sale_price=250000.0,
            now=NOW,
        )
        params.update(kwargs)
        return self.pipe.score_parcel(props, **params)

    def test_clean_absentee_individual_on_a_large_enough_lot_is_tier_a(self):
        scored = self.score()
        self.assertEqual(scored["tier"], "A")
        self.assertIn("QUAL:R2", scored["tier_reasons"])
        self.assertIn("START:B", scored["tier_reasons"])
        self.assertIn("PROMOTE_A:", scored["tier_reasons"])
        self.assertIn("lot>=8000", scored["tier_reasons"])
        self.assertIn("clean_absentee", scored["tier_reasons"])
        self.assertIn("Individual", scored["tier_reasons"])
        self.assertIn("HOLD_BUMP:SKIP:hold_years=8", scored["tier_reasons"])
        self.assertNotIn("A_GATE", scored["tier_reasons"])
        self.assertNotIn("DEMOTE_C", scored["tier_reasons"])
        self.assertEqual(scored["lot_to_building_ratio"], 4.5)
        self.assertEqual(scored["current_use"], "Single-family")
        self.assertEqual(scored["hold_duration_years"], 8.0)
        self.assertFalse(scored["non_market"])
        self.assertEqual(scored["flags"], "")

    def test_promote_can_come_from_the_lot_to_building_ratio(self):
        scored = self.score(
            props={"LAND_SF": 5000, "GROSS_AREA": 1000, "TOTAL_VALUE": 400000}
        )
        self.assertEqual(scored["tier"], "A")
        self.assertIn("ratio>=4.0", scored["tier_reasons"])
        self.assertEqual(scored["lot_to_building_ratio"], 5.0)
        # 5000 is not under the small-lot line.
        self.assertNotIn("SMALL_LOT", scored["tier_reasons"])

    def test_mfr_lot_threshold_promotes_below_8000(self):
        scored = self.score(
            zone="3F-6000",
            lane="MFR",
            props={
                "LAND_SF": 6500,
                "GROSS_AREA": 3000,
                "LU_DESC": "THREE-FAM DWELLING",
                "TOTAL_VALUE": 400000,
            },
        )
        self.assertEqual(scored["tier"], "A")
        self.assertIn("mfr_lot>=6000", scored["tier_reasons"])
        self.assertEqual(scored["current_use"], "Three-family")
        self.assertTrue(self.pipe.is_mfr_family_zone("3F-6000"))

    def test_mfr_threshold_does_not_apply_outside_the_mfr_family(self):
        scored = self.score(
            props={"LAND_SF": 6500, "GROSS_AREA": 4000, "TOTAL_VALUE": 400000}
        )
        self.assertEqual(scored["tier"], "B")
        self.assertIn("size/ratio_not_met", scored["tier_reasons"])

    def test_size_miss_stays_at_b(self):
        scored = self.score(
            props={"LAND_SF": 5000, "GROSS_AREA": 4000, "TOTAL_VALUE": 400000}
        )
        self.assertEqual(scored["tier"], "B")
        self.assertIn("PROMOTE_A:SKIP:size/ratio_not_met", scored["tier_reasons"])
        self.assertIn("HOLD_BUMP:SKIP:hold_years=8", scored["tier_reasons"])
        self.assertEqual(scored["lot_to_building_ratio"], 1.25)
        self.assertEqual(scored["flags"], "")

    def test_not_absentee_blocks_promotion(self):
        scored = self.score(clean_absentee=False)
        self.assertEqual(scored["tier"], "B")
        self.assertIn("not_clean_absentee", scored["tier_reasons"])
        self.assertNotIn("A_GATE", scored["tier_reasons"])

    def test_investor_cannot_be_promoted_on_size_alone(self):
        scored = self.score(
            owner_type="Investor",
            sale_date="2010-01-01",
            sale_price=400000,
        )
        self.assertEqual(scored["tier"], "B")
        self.assertIn("owner=Investor", scored["tier_reasons"])
        self.assertNotIn("DEMOTE_C", scored["tier_reasons"])

    def test_trust_bump_promotes_a_b_that_missed_size(self):
        scored = self.score(
            owner_type="Trust-Estate",
            props={"LAND_SF": 5000, "GROSS_AREA": 4000, "TOTAL_VALUE": 400000},
        )
        self.assertEqual(scored["tier"], "A")
        self.assertIn("PROMOTE_A:SKIP:", scored["tier_reasons"])
        self.assertIn("TRUST_BUMP:B->A", scored["tier_reasons"])
        self.assertNotIn("A_GATE", scored["tier_reasons"])

    def test_trust_bump_on_an_already_promoted_parcel_stays_at_a(self):
        scored = self.score(owner_type="Trust-Estate")
        self.assertEqual(scored["tier"], "A")
        self.assertIn("TRUST_BUMP:A->A", scored["tier_reasons"])

    def test_hold_bump_boundary(self):
        long_hold = self.score(
            sale_date="2006-06-01",
            props={"LAND_SF": 5000, "GROSS_AREA": 4000, "TOTAL_VALUE": 400000},
            clean_absentee=False,
        )
        # Size miss, not absentee: stay B, then 20 years bumps B to A,
        # then A-gate caps it back to B because the owner is not absent.
        self.assertIn("HOLD_BUMP:B->A:hold_years=20", long_hold["tier_reasons"])
        self.assertIn("A_GATE:A->B:not_clean_absentee", long_hold["tier_reasons"])
        self.assertEqual(long_hold["tier"], "B")
        self.assertEqual(long_hold["hold_duration_years"], 20.0)

        short = self.score(sale_date="2007-06-01", clean_absentee=False)
        self.assertIn("HOLD_BUMP:SKIP:hold_years=19", short["tier_reasons"])
        self.assertEqual(short["tier"], "B")

    def test_hold_and_trust_together_with_clean_absentee_stay_at_a(self):
        scored = self.score(
            owner_type="Trust-Estate",
            sale_date="1990-01-01",
            props={"LAND_SF": 4500, "GROSS_AREA": 3000, "TOTAL_VALUE": 300000},
        )
        self.assertEqual(scored["tier"], "A")
        self.assertIn("TRUST_BUMP:B->A", scored["tier_reasons"])
        self.assertIn("HOLD_BUMP:A->A:hold_years=36", scored["tier_reasons"])
        self.assertEqual(scored["hold_duration_years"], 36.0)

    def test_missing_sale_date_skips_the_hold_bump(self):
        scored = self.score(sale_date=None, sale_price=None)
        self.assertEqual(scored["tier"], "A")
        self.assertIn("HOLD_BUMP:SKIP:null_sale_date", scored["tier_reasons"])
        self.assertEqual(scored["hold_duration_years"], "")

    def test_a_gate_caps_a_trust_that_is_not_clean_absentee(self):
        scored = self.score(
            owner_type="Trust-Estate",
            clean_absentee=False,
            props={"LAND_SF": 5000, "GROSS_AREA": 4000, "TOTAL_VALUE": 400000},
            sale_date="2022-01-01",
        )
        self.assertEqual(scored["tier"], "B")
        self.assertIn("TRUST_BUMP:B->A", scored["tier_reasons"])
        self.assertIn("A_GATE:A->B:not_clean_absentee", scored["tier_reasons"])
        self.assertNotIn("DEMOTE_C", scored["tier_reasons"])

    def test_small_lot_demotes_to_c_outside_east_boston(self):
        scored = self.score(
            props={"LAND_SF": 3999, "GROSS_AREA": 2000, "TOTAL_VALUE": 300000}
        )
        self.assertEqual(scored["tier"], "C")
        self.assertIn("DEMOTE_C:SMALL_LOT", scored["tier_reasons"])
        self.assertIn("small lot", scored["flags"])
        # 3999 is under 8000 and the ratio is about 2, so promotion already failed.
        self.assertIn("size/ratio_not_met", scored["tier_reasons"])

    def test_lot_at_the_small_lot_line_is_not_demoted(self):
        scored = self.score(
            props={"LAND_SF": 4000, "GROSS_AREA": 3000, "TOTAL_VALUE": 300000},
            clean_absentee=False,
        )
        self.assertEqual(scored["tier"], "B")
        self.assertNotIn("SMALL_LOT", scored["tier_reasons"])

    def test_east_boston_small_lot_is_not_demoted(self):
        scored = self.score(
            zone="EBR-3",
            lane="EB3_EB4",
            props={"LAND_SF": 2500, "GROSS_AREA": 1800, "TOTAL_VALUE": 300000},
        )
        self.assertEqual(scored["tier"], "B")
        self.assertNotIn("SMALL_LOT", scored["tier_reasons"])
        self.assertNotIn("DEMOTE_C", scored["tier_reasons"])

    def test_adjacent_lot_demotes_even_when_size_would_promote(self):
        scored = self.score(clean_absentee=False, adjacent_lot=True)
        self.assertEqual(scored["tier"], "C")
        self.assertIn("DEMOTE_C:ADJACENT_LOT", scored["tier_reasons"])
        self.assertIn("adjacent-lot owner", scored["flags"])

    def test_recent_investor_demotes(self):
        scored = self.score(
            owner_type="Investor",
            sale_date="2026-01-15",
            sale_price=350000,
        )
        self.assertEqual(scored["tier"], "C")
        self.assertIn("RECENT_INVESTOR", scored["tier_reasons"])
        self.assertIn("recent investor purchase", scored["flags"])

    def test_old_investor_purchase_is_not_the_recent_demotion(self):
        scored = self.score(
            owner_type="Investor",
            sale_date="2010-01-15",
            sale_price=350000,
        )
        self.assertEqual(scored["tier"], "B")
        self.assertNotIn("RECENT_INVESTOR", scored["tier_reasons"])

    def test_investor_month_threshold_is_read_from_settings(self):
        self.pipe.thr["investor_recent_months"] = 0
        scored = self.score(
            owner_type="Investor",
            sale_date="2026-06-01",
            sale_price=350000,
        )
        self.assertNotIn("RECENT_INVESTOR", scored["tier_reasons"])
        self.pipe.thr["investor_recent_months"] = 1000
        scored = self.score(
            owner_type="Investor",
            sale_date="2001-01-01",
            sale_price=350000,
        )
        self.assertIn("RECENT_INVESTOR", scored["tier_reasons"])
        self.assertEqual(scored["tier"], "C")

    def test_mixed_use_lane_is_always_tier_c(self):
        scored = self.score(
            lane="MIXED_USE",
            props={
                "LAND_SF": 12000,
                "GROSS_AREA": 2000,
                "LU_DESC": "RES /COMMERCIAL USE",
                "TOTAL_VALUE": 400000,
            },
        )
        self.assertEqual(scored["tier"], "C")
        self.assertIn("DEMOTE_C:MIXED_USE", scored["tier_reasons"])
        self.assertIn("mixed use", scored["flags"])
        self.assertEqual(scored["current_use"], "RES /COMMERCIAL USE")

    def test_mixed_use_description_demotes_even_if_the_lane_name_differs(self):
        scored = self.score(
            props={
                "LU_DESC": "MULTIPLE BLDGS/1 LOT",
                "LAND_SF": 9000,
                "GROSS_AREA": 2000,
                "TOTAL_VALUE": 400000,
            }
        )
        self.assertEqual(scored["tier"], "C")
        self.assertIn("MIXED_USE", scored["tier_reasons"])

    def test_non_market_with_no_positive_signal_demotes(self):
        scored = self.score(
            clean_absentee=False,
            sale_date="2024-01-01",
            sale_price=100,
            props={"LAND_SF": 5000, "GROSS_AREA": 4000, "TOTAL_VALUE": 400000},
        )
        self.assertTrue(scored["non_market"])
        self.assertEqual(scored["tier"], "C")
        self.assertIn("NON_MARKET_NO_SIGNAL", scored["tier_reasons"])
        self.assertIn("non-market transfer", scored["flags"])
        self.assertIn("non-market no positive signal", scored["flags"])

    def test_non_market_with_a_positive_signal_keeps_the_tier(self):
        scored = self.score(sale_price=100)
        self.assertTrue(scored["non_market"])
        self.assertEqual(scored["tier"], "A")
        self.assertIn("NON_MARKET:has_positive_signal", scored["tier_reasons"])
        self.assertIn("non-market transfer", scored["flags"])
        self.assertNotIn("NON_MARKET_NO_SIGNAL", scored["tier_reasons"])

    def test_non_market_assessed_percent_counts(self):
        # 100,000 is above the $1,000 cap but under 25% of a $500,000 assessment.
        scored = self.score(sale_price=100000, clean_absentee=False, sale_date="2023-01-01")
        # Lot is 9000 so size is a positive signal. Tier stays B (not absentee).
        self.assertTrue(scored["non_market"])
        self.assertEqual(scored["tier"], "B")
        self.assertIn("NON_MARKET:has_positive_signal", scored["tier_reasons"])

    def test_several_demotions_are_listed_together(self):
        scored = self.score(
            owner_type="Investor",
            adjacent_lot=True,
            clean_absentee=False,
            sale_date="2026-03-01",
            sale_price=50,
            lane="MIXED_USE",
            props={
                "LAND_SF": 2000,
                "GROSS_AREA": 1500,
                "LU_DESC": "RES /COMMERCIAL USE",
                "TOTAL_VALUE": 300000,
            },
        )
        self.assertEqual(scored["tier"], "C")
        reasons = scored["tier_reasons"]
        self.assertIn("SMALL_LOT", reasons)
        self.assertIn("ADJACENT_LOT", reasons)
        self.assertIn("RECENT_INVESTOR", reasons)
        self.assertIn("MIXED_USE", reasons)
        self.assertIn("NON_MARKET_NO_SIGNAL", reasons)
        flags = scored["flags"]
        self.assertIn("recent investor purchase", flags)
        self.assertIn("non-market transfer", flags)
        self.assertIn("adjacent-lot owner", flags)
        self.assertIn("small lot", flags)
        self.assertIn("mixed use", flags)
        self.assertIn("non-market no positive signal", flags)

    def test_flag_list_does_not_repeat_a_reason(self):
        scored = self.score(
            owner_type="Investor",
            sale_date="2026-03-01",
            sale_price=50,
            clean_absentee=False,
            props={"LAND_SF": 2000, "GROSS_AREA": 1500, "TOTAL_VALUE": 100},
        )
        flags = [part for part in scored["flags"].split(";") if part]
        self.assertEqual(len(flags), len(set(flags)))

    def test_vacant_land_does_not_use_the_ratio(self):
        scored = self.score(
            props={
                "LAND_SF": 5000,
                "GROSS_AREA": 100,
                "LU_DESC": "RESIDENTIAL LAND",
                "TOTAL_VALUE": 200000,
            }
        )
        self.assertEqual(scored["tier"], "B")
        self.assertEqual(scored["lot_to_building_ratio"], "")
        self.assertEqual(scored["current_use"], "Vacant land")
        self.assertNotIn("ratio>=", scored["tier_reasons"])

    def test_vacant_land_over_8000_square_feet_can_still_promote(self):
        scored = self.score(
            props={
                "LAND_SF": 9000,
                "GROSS_AREA": 0,
                "LU_DESC": "RES LAND (Secondary)",
                "TOTAL_VALUE": 200000,
            }
        )
        self.assertEqual(scored["tier"], "A")
        self.assertEqual(scored["current_use"], "Vacant land")
        self.assertEqual(scored["lot_to_building_ratio"], "")
        self.assertIn("lot>=8000", scored["tier_reasons"])

    def test_unknown_use_label_is_left_as_the_assessor_text(self):
        scored = self.score(props={"LU_DESC": "CONDO MAIN"})
        self.assertEqual(scored["current_use"], "CONDO MAIN")

    def test_two_family_label(self):
        scored = self.score(props={"LU_DESC": "TWO-FAM DWELLING"})
        self.assertEqual(scored["current_use"], "Two-family")

    def test_thresholds_are_live_not_hardcoded(self):
        self.pipe.thr["promote_lot_sf"] = 100
        self.pipe.thr["demote_small_lot_sf"] = 10
        scored = self.score(
            props={"LAND_SF": 150, "GROSS_AREA": 100, "TOTAL_VALUE": 10000}
        )
        self.assertEqual(scored["tier"], "A")
        self.assertIn("lot>=100", scored["tier_reasons"])

    def test_a_gate_note_survives_a_later_demotion(self):
        scored = self.score(
            owner_type="Trust-Estate",
            clean_absentee=False,
            sale_date="2022-01-01",
            props={"LAND_SF": 3000, "GROSS_AREA": 2000, "TOTAL_VALUE": 200000},
        )
        self.assertEqual(scored["tier"], "C")
        self.assertIn("A_GATE:A->B", scored["tier_reasons"])
        self.assertIn("DEMOTE_C:SMALL_LOT", scored["tier_reasons"])

    def test_sale_price_is_echoed(self):
        scored = self.score(sale_price=123456.0)
        self.assertEqual(scored["sale_price"], 123456.0)


if __name__ == "__main__":
    unittest.main()
