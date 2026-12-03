import unittest

from cardsharp.decklist import DeckCard, DeckListError, parse_decklist


class DeckListTests(unittest.TestCase):
    def test_normalizes_pr_sv_promo_set_code_to_svp(self) -> None:
        cards = parse_decklist("2 Promo Card PR-SV 12\n1 Promo Card SVP 012\n")

        self.assertEqual(cards, [DeckCard(3, "Promo Card", "SVP", "12")])

    def test_parses_limitless_sections_and_merges_duplicate_cards(self) -> None:
        cards = parse_decklist(
            "Pokémon: 6\n"
            "4 Duskull PRE 35\n"
            "2 duskull PRE 035\n"
            "Trainer: 2\n"
            "2 Ultra Ball MEG 131\n"
            "Energy: 0\n"
        )

        self.assertEqual(
            cards,
            [
                DeckCard(6, "Duskull", "PRE", "35"),
                DeckCard(2, "Ultra Ball", "MEG", "131"),
            ],
        )

    def test_rejects_malformed_rows_and_excessive_merged_quantity(self) -> None:
        with self.assertRaisesRegex(DeckListError, "Could not parse every"):
            parse_decklist("Pokémon: 4\nnot a card row\n")

        with self.assertRaisesRegex(DeckListError, "combined quantity"):
            parse_decklist("50 Duskull PRE 35\n50 Duskull PRE 35\n")

    def test_requires_at_least_one_card_row(self) -> None:
        with self.assertRaisesRegex(DeckListError, "No card rows found"):
            parse_decklist("Pokémon: 0\n\n")


if __name__ == "__main__":
    unittest.main()
