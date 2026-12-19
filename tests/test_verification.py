import json
import os
import tempfile
import unittest
from unittest import mock

import ai_info
from utils import build_prompt, carry_over, has_priced_plans, is_official_source, retrieved_only, strip_provenance, verify_profile


def profile(**overrides):
    data = {
        "slug": "nenva",
        "description": "Privacy-first personal AI assistant for macOS.",
        "identityMatch": True,
        "sources": ["https://nenva.co/", "https://github.com/Anjadhe/Anjadhe"],
    }
    data.update(overrides)
    return data


class OfficialSourceTest(unittest.TestCase):
    def test_matches_the_site_its_subdomains_and_bare_domains(self):
        self.assertTrue(is_official_source("https://www.nenva.co/pricing", "https://nenva.co"))
        self.assertTrue(is_official_source("https://docs.devin.ai/release-notes", "https://devin.ai"))
        self.assertTrue(is_official_source("devin.ai", "https://app.devin.ai"))

    def test_rejects_a_same_named_domain(self):
        self.assertFalse(is_official_source("https://nenva.com", "https://nenva.co"))
        self.assertFalse(is_official_source("https://notnenva.co", "https://nenva.co"))

    def test_code_hosts_must_share_the_account(self):
        official = "https://github.com/Anjadhe/Anjadhe"
        self.assertTrue(is_official_source("https://github.com/anjadhe/Anjadhe/releases", official))
        self.assertFalse(is_official_source("https://github.com/someone/nenva", official))


class VerifyProfileTest(unittest.TestCase):
    def test_accepts_a_grounded_profile(self):
        self.assertIsNone(verify_profile(profile(), "https://nenva.co"))

    def test_rejects_unconfirmed_identity(self):
        self.assertIn("confirm", verify_profile(profile(identityMatch=False), "https://nenva.co"))
        self.assertIn("confirm", verify_profile(profile(identityMatch="true"), "https://nenva.co"))

    def test_rejects_missing_or_unofficial_sources(self):
        self.assertIn("no sources", verify_profile(profile(sources=[]), "https://nenva.co"))
        self.assertIn("official site", verify_profile(profile(sources=["https://nenva.com"]), "https://nenva.co"))

    def test_without_an_official_url_any_source_is_enough(self):
        self.assertIsNone(verify_profile(profile(sources=["https://example.com"])))

    def test_sources_the_search_never_returned_are_dropped(self):
        claimed = ["https://nenva.co/", "https://github.com/Anjadhe/Anjadhe", "nenva.co"]
        self.assertEqual(retrieved_only(claimed, ["https://www.nenva.co/download"]), ["https://nenva.co/", "nenva.co"])
        self.assertEqual(retrieved_only("https://nenva.co", ["nenva.co"]), [])

    def test_strip_provenance_keeps_the_published_schema(self):
        self.assertEqual(set(strip_provenance(profile())), {"slug", "description"})

    def test_prompt_forbids_guessing(self):
        prompt = build_prompt("Anjadhe", "nenva", "nenva", "https://nenva.co")
        self.assertIn("An empty field is always better than a plausible guess", prompt)
        self.assertIn('"identityMatch": true', prompt)

    def test_prompt_asks_for_priced_plans(self):
        self.assertIn("Plan ($X/month)", build_prompt("Anjadhe", "nenva", "nenva", "https://nenva.co"))


class CarryOverTest(unittest.TestCase):
    def test_recognises_priced_plans(self):
        self.assertTrue(has_priced_plans("Claude Pro ($20/mo), Max 5x ($100/mo)."))
        self.assertTrue(has_priced_plans("Paid plans start at $8/month (Plus)."))
        self.assertFalse(has_priced_plans("Subscriptions (Plus, Premium, Super, Ultra) ranging from $8/month to $200/month."))
        self.assertFalse(has_priced_plans("Available via plans (Pro, Max, Team, Enterprise)."))
        self.assertFalse(has_priced_plans(None))
        self.assertTrue(has_priced_plans("Max 5x ($100/mo) and Pro ($20/month, billed annually)."))
        self.assertFalse(has_priced_plans("Plus, Premium plans ($8/month to $200/month)."))
        self.assertFalse(has_priced_plans("Paid tiers ($8/month)."))
        self.assertTrue(has_priced_plans("Pro plan ($20/month)."))
        self.assertTrue(has_priced_plans("Teams tier ($30/seat/month)."))
        self.assertTrue(has_priced_plans("Go subscription ($10/month)."))
        self.assertFalse(has_priced_plans("Paid subscriptions ($10/month)."))
        self.assertFalse(has_priced_plans("Paid plan ($10/month)."))
        self.assertFalse(has_priced_plans("Paid tier ($10/month)."))
        self.assertFalse(has_priced_plans("Offers a paid subscription ($10/month)."))
        self.assertFalse(has_priced_plans("Subscription ($10/month)."))
        self.assertTrue(has_priced_plans("Code Max ($10/month including $50 in credits)."))
        self.assertTrue(has_priced_plans("Starting at $30/month (Heavy at $70/month; Max at $100/month)."))
        self.assertFalse(has_priced_plans("Team plan ($19 - $39 per user)."))

    def test_generic_paid_plan_does_not_replace_named_prices(self):
        previous = {"pricingDetail": "Pro ($20/month), Max ($100/month)."}
        data = carry_over({"pricing": "paid", "pricingDetail": "Paid plan ($10/month)."}, previous)
        self.assertEqual(data["pricingDetail"], previous["pricingDetail"])

    def test_keeps_curated_lifecycle_fields(self):
        previous = {"slug": "continue", "status": "discontinued", "successor": "cursor"}
        self.assertEqual(
            carry_over({"slug": "continue", "description": "New."}, previous),
            {"slug": "continue", "description": "New.", "status": "discontinued", "successor": "cursor"},
        )

    def test_curated_fields_override_generated_ones(self):
        previous = {"status": "discontinued", "successor": "cursor"}
        self.assertEqual(carry_over({"status": "active", "successor": "other"}, previous), previous)

    def test_tool_that_became_free_keeps_its_new_text(self):
        fresh = {"pricing": "free", "pricingDetail": "Now free for everyone."}
        previous = {"pricing": "paid", "pricingDetail": "Pro ($20/month)."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_keeps_published_priced_plans_when_new_text_drops_prices(self):
        previous = {"pricingDetail": "Pro ($20/mo), Max ($100/mo)."}
        self.assertEqual(carry_over({"pricingDetail": "Pro and Max plans."}, previous), previous)

    def test_prefers_new_priced_plans(self):
        fresh = {"pricingDetail": "Pro ($25/mo)."}
        self.assertEqual(carry_over(dict(fresh), {"pricingDetail": "Pro ($20/mo)."}), fresh)

    def test_keeps_pricing_and_verdict_when_terms_disappear(self):
        for detail in (
            "Pro ($17/month annually or $20/month).",
            "Pro ($20/month) with credits, or use your own API keys.",
            "Free self-hosting under MIT. Pro ($20/month).",
            "Free tier limited to 100 scans per month.",
            "Free trial for 14 days.",
        ):
            with self.subTest(detail=detail):
                previous = {"pricing": "freemium", "pricingDetail": detail, "verdict": "Published."}
                fresh = {
                    "pricing": "freemium",
                    "pricingDetail": "Pro ($20/month).",
                    "verdict": "New price.",
                    "description": "New description.",
                }
                self.assertEqual(carry_over(fresh, previous), {**previous, "description": "New description."})

    def test_rejected_pricing_alone_does_not_advance_the_date(self):
        previous = {"pricing": "paid", "pricingDetail": "Pro ($20/month).", "lastUpdated": "2026-11-25"}
        fresh = {**previous, "pricingDetail": "", "lastUpdated": "2026-12-15"}
        self.assertEqual(carry_over(fresh, previous), previous)

    def test_preserves_credit_billing_when_a_plan_list_changes_the_tier(self):
        previous = {"pricing": "paid", "pricingDetail": "Pro costs $0.012 per credit."}
        fresh = {"pricing": "freemium", "pricingDetail": "Pro ($30/month)."}
        self.assertEqual(carry_over(fresh, previous), previous)

    def test_accepts_an_added_free_tier_with_existing_terms(self):
        previous = {"pricing": "paid", "pricingDetail": "Pro ($30/month)."}
        fresh = {"pricing": "freemium", "pricingDetail": "Free starter, Pro ($30/month)."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_paid_only_summary_does_not_remove_the_free_tier(self):
        previous = {"pricing": "freemium", "pricingDetail": "Free starter, Pro ($30/month)."}
        fresh = {"pricing": "paid", "pricingDetail": "Pro ($30/month)."}
        self.assertEqual(carry_over(fresh, previous), previous)

    def test_credit_wording_does_not_block_new_paid_price(self):
        previous = {"pricingDetail": "Pro ($20/mo) with 100 usage credits."}
        fresh = {"pricingDetail": "Pro ($25/mo) with 100 credits."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)
        self.assertEqual(carry_over({"pricingDetail": "Pro ($25/mo)."}, previous), previous)

    def test_included_credits_do_not_replace_separate_credit_charges(self):
        for charge in (
            "Usage credits are billed separately.",
            "Credits are billed through your coding agent.",
            "Credits are charged to your credit card.",
            "Extra credits are charged to your balance due.",
            "Extra credits are charged after the allowance runs out.",
            "Buy additional usage credits.",
        ):
            with self.subTest(charge=charge):
                previous = {"pricingDetail": f"Pro ($20/mo) includes 100 credits. {charge}"}
                fresh = {"pricingDetail": "Pro ($25/mo) includes 100 credits."}
                self.assertEqual(carry_over(fresh, previous), previous)

    def test_credit_fee_is_independent_of_included_balance_debits(self):
        fee = {"pricingDetail": "Pro ($20/mo). Additional credits are available for a fee."}
        included = {"pricingDetail": "Pro ($30/mo) includes 100 credits."}
        self.assertEqual(carry_over(dict(included), fee), fee)
        for target in ("against the included balance", "to the included balance", "to your monthly allowance"):
            with self.subTest(target=target):
                debit = {"pricingDetail": f"Pro ($25/mo). Credits are charged {target}."}
                self.assertEqual(carry_over(dict(debit), fee), fee)
                self.assertEqual(carry_over(dict(included), debit), included)

    def test_explicit_credit_fee_allows_reworded_billing(self):
        previous = {"pricingDetail": "Pro ($20/mo). Credits are billed separately."}
        fresh = {"pricingDetail": "Pro ($25/mo). Additional credits are available for a fee."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_spending_credits_on_add_ons_does_not_imply_credits_are_for_sale(self):
        previous = {"pricingDetail": "Pro ($20/mo). Extra credits are available for purchase."}
        fresh = {"pricingDetail": "Pro ($25/mo) includes 100 credits for purchase of add-ons."}
        self.assertEqual(carry_over(fresh, previous), previous)

    def test_included_bonus_credits_are_not_a_charge(self):
        previous = {"pricingDetail": "Pro ($20/mo) includes 100 additional credits."}
        fresh = {"pricingDetail": "Pro ($25/mo) includes 100 more credits."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_purchase_terms_survive_changes_in_auxiliary_verbs(self):
        previous = {"pricingDetail": "Pro ($20/mo). Credits can be purchased separately."}
        fresh = {"pricingDetail": "Pro ($25/mo). Credits may be purchased separately."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)
        self.assertEqual(carry_over({"pricingDetail": "Pro ($30/mo) includes credits."}, fresh), fresh)

    def test_equivalent_credit_charges_allow_a_price_update(self):
        previous = {"pricingDetail": "Pro ($20/mo) includes 100 credits. Usage credits cost extra."}
        fresh = {"pricingDetail": "Pro ($25/mo) includes 100 credits. Additional credits are billed separately."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_credit_allowance_does_not_replace_usage_billing(self):
        previous = {"pricingDetail": "Pro ($20/mo) with 100 credits and usage-based overages."}
        fresh = {"pricingDetail": "Pro ($25/mo) with 100 credits."}
        self.assertEqual(carry_over(fresh, previous), previous)

    def test_distinct_billing_terms_do_not_substitute_for_each_other(self):
        for old, new in [("Free trial", "Free beta"), ("Bring-your-own-key", "Pay-as-you-go")]:
            with self.subTest(old=old):
                previous = {"pricingDetail": old}
                self.assertEqual(carry_over({"pricingDetail": new}, previous), previous)

    def test_accepts_a_newly_published_plan_price(self):
        previous = {"pricing": "paid", "pricingDetail": "Contact sales."}
        fresh = {"pricing": "paid", "pricingDetail": "Pro ($30/month)."}
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_free_price_punctuation_does_not_block_new_paid_price(self):
        for price in ("$0.", "$0.00."):
            with self.subTest(price=price):
                previous = {"pricingDetail": f"Free at {price} Pro ($20/mo)."}
                fresh = {"pricingDetail": "Free $0/month, Pro ($25/mo)."}
                self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_fractional_prices_still_count(self):
        previous = {"pricingDetail": "Pro ($20/month) plus $0.012 per request."}
        self.assertEqual(carry_over({"pricingDetail": "Pro ($25/month)."}, previous), previous)

    def test_prose_prices_survive_a_partial_plan_list(self):
        previous = {"pricingDetail": "Pro costs $20/month and Team costs $35/month."}
        fresh = {"pricingDetail": "Free ($0/month), Pro ($25/month)."}
        self.assertEqual(carry_over(fresh, previous), previous)

    def test_preserves_local_support_in_the_stack_matcher_preview(self):
        previous = {"description": "Runs locally.", "tags": ["cli"]}
        fresh = {"description": "Long paragraph. " * 12 + "Runs locally.", "tags": ["editor"]}
        self.assertEqual(carry_over(dict(fresh), previous), previous)
        self.assertEqual(carry_over(dict(fresh), previous, catalog_notes="Self-hosted CLI"), fresh)
        fresh["tags"] = ["Ollama"]
        self.assertEqual(carry_over(dict(fresh), previous), fresh)

    def test_keeps_published_pricing_text_when_new_text_is_empty(self):
        previous = {"pricingDetail": "Free and open source; you pay your model provider."}
        for empty in ("", "  ", None):
            data = carry_over({"pricing": "free", "pricingDetail": empty}, previous)
            self.assertEqual(data["pricingDetail"], previous["pricingDetail"])

    def test_tool_that_became_free_does_not_keep_old_prices_in_empty_text(self):
        data = carry_over({"pricing": "free", "pricingDetail": ""}, {"pricing": "paid", "pricingDetail": "Pro ($20/mo)."})
        self.assertEqual(data["pricingDetail"], "")

    def test_free_tool_keeps_free_plan_text_when_new_text_is_empty(self):
        previous = {"pricing": "free", "pricingDetail": "Free ($0/month)."}
        data = carry_over({"pricing": "free", "pricingDetail": ""}, previous)
        self.assertEqual(data["pricingDetail"], previous["pricingDetail"])

    def test_open_source_tool_keeps_its_text_when_new_text_is_empty(self):
        previous = {"pricing": "open-source", "pricingDetail": "Free under MIT; pay your model provider."}
        data = carry_over({"pricing": "free", "pricingDetail": ""}, previous)
        self.assertEqual((data["pricing"], data["pricingDetail"]), ("open-source", previous["pricingDetail"]))

    def test_keeps_published_name_and_company(self):
        previous = {"name": "Superset", "company": "Superset"}
        data = carry_over({"name": "Paradev", "company": "Paradev Inc."}, previous)
        self.assertEqual((data["name"], data["company"]), ("Superset", "Superset"))

    def test_open_source_pricing_is_not_downgraded(self):
        data = carry_over({"pricing": "freemium"}, {"pricing": "open-source"})
        self.assertEqual(data["pricing"], "open-source")

    def test_open_source_tool_that_dropped_paid_plans_keeps_fresh_text(self):
        previous = {"pricing": "open-source", "pricingDetail": "Free core, Pro ($20/month)."}
        data = carry_over({"pricing": "free", "pricingDetail": "Free and open source."}, previous)
        self.assertEqual(data, {"pricing": "open-source", "pricingDetail": "Free and open source."})

    def test_without_previous_profile_nothing_changes(self):
        self.assertEqual(carry_over({"pricingDetail": "Free."}, None), {"pricingDetail": "Free."})


class FakeProvider:
    def __init__(self, result):
        self.result = result

    def get_tool_profile(self, *args):
        if isinstance(self.result, Exception):
            raise self.result
        return dict(self.result)


class GetToolInfoTest(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        ai_info.enriched_data.clear()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()
        ai_info.enriched_data.clear()

    def run_with(self, providers, previous=None):
        with mock.patch.object(ai_info, "get_provider", side_effect=lambda name: FakeProvider(providers[name])):
            ai_info.get_tool_info(
                "Anjadhe", "nenva", "nenva", "exa", "gemini", url="https://nenva.co", previous=previous
            )
        if not os.path.exists("enriched_data.json"):
            return []
        with open("enriched_data.json", encoding="utf-8") as f:
            return json.load(f)

    def test_stores_a_verified_profile_without_provenance_fields(self):
        stored = self.run_with({"exa": profile(), "gemini": RuntimeError("unused")})
        self.assertEqual(stored, [strip_provenance(profile())])

    def test_falls_back_when_the_primary_profile_is_rejected(self):
        gemini = profile(description="From Gemini.")
        stored = self.run_with({"exa": profile(sources=["https://nenva.com"]), "gemini": gemini})
        self.assertEqual(stored[0]["description"], "From Gemini.")

    def test_keeps_the_published_profile_when_every_provider_fails_verification(self):
        previous = {"slug": "nenva", "description": "Published."}
        stored = self.run_with(
            {"exa": profile(identityMatch=False), "gemini": RuntimeError("down")}, previous=previous
        )
        self.assertEqual(stored, [previous])

    def test_carries_curated_fields_into_a_fresh_profile(self):
        previous = {"slug": "nenva", "status": "discontinued", "successor": "cursor"}
        stored = self.run_with({"exa": profile(), "gemini": RuntimeError("unused")}, previous=previous)
        self.assertEqual(stored[0]["status"], "discontinued")
        self.assertEqual(stored[0]["successor"], "cursor")

    def test_publishes_curated_and_lifecycle_profiles_without_calling_providers(self):
        for previous in (
            {"slug": "nenva", "description": "Hand-written.", "curated": True},
            {"slug": "nenva", "description": "Winding down on Nov 20.", "status": "winding-down"},
        ):
            ai_info.enriched_data.clear()
            with mock.patch.object(ai_info, "get_provider") as get_provider:
                ai_info.get_tool_info("Anjadhe", "nenva", "nenva", "exa", "gemini", previous=previous)
            get_provider.assert_not_called()
            with open("enriched_data.json", encoding="utf-8") as f:
                self.assertEqual(json.load(f), [previous])

    def test_leaves_out_a_new_tool_with_no_trustworthy_profile(self):
        self.assertEqual(self.run_with({"exa": profile(sources=[]), "gemini": profile(sources=[])}), [])


if __name__ == "__main__":
    unittest.main()
