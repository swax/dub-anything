"""cloud.py offers: an offer whose address isn't where its listing says is marked, not rented."""

import pathlib
import sys
import unittest

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.cloud import cloud_offers


class ListedCountry(unittest.TestCase):
    def test_reads_the_code_a_listing_ends_with(self):
        self.assertEqual(cloud_offers.listed_country("Alberta, CA"), "CA")
        self.assertEqual(cloud_offers.listed_country("The Netherlands, NL"), "NL")
        self.assertEqual(cloud_offers.listed_country("JP"), "JP")

    def test_a_listing_without_a_code_has_none(self):
        self.assertEqual(cloud_offers.listed_country(""), "")
        self.assertEqual(cloud_offers.listed_country(None), "")
        self.assertEqual(cloud_offers.listed_country("somewhere"), "")


class Verdict(unittest.TestCase):
    def test_listing_and_address_in_one_country_pass(self):
        self.assertEqual(cloud_offers.verdict("Alberta, CA", "CA"), "")
        self.assertEqual(cloud_offers.verdict("France, FR", "fr"), "")

    def test_an_address_in_another_country_is_a_problem(self):
        self.assertIn("listed in PL", cloud_offers.verdict("Poland, PL", "DE"))

    def test_an_address_where_hugging_face_is_blocked_is_a_problem_whatever_the_listing(self):
        self.assertIn("Hugging Face", cloud_offers.verdict("California, US", "CN"))
        self.assertIn("Hugging Face", cloud_offers.verdict("", "HK"))

    def test_an_address_that_could_not_be_located_is_a_problem(self):
        self.assertEqual(cloud_offers.verdict("Oregon, US", ""), "address not located")
        self.assertEqual(cloud_offers.verdict("Oregon, US", None), "address not located")

    def test_a_listing_without_a_country_passes_on_a_reachable_address(self):
        self.assertEqual(cloud_offers.verdict("", "US"), "")


if __name__ == "__main__":
    unittest.main()
