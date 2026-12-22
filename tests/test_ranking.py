from __future__ import annotations

import pytest

from seerr_scout.ranking import content_words, overlap, rarity, typical_votes, weighted_rating, words


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("zombies", "Zombie"),
        ("families", "family"),
        ("dancing", "dance"),
        ("kidnapped", "kidnapping"),
        ("witches", "witch"),
        ("children", "child"),
        ("Pokémon", "pokemon"),
        ("Smørrebrød", "smorrebrod"),
        ("Ocean's", "oceans"),
        ("tattooed", "tattoo"),
        ("S.W.A.T.", "SWAT"),
        ("M*A*S*H", "Mash"),
        ("J. J. Abrams", "J.J. Abrams"),
        ("Mr.Nobody", "Mr. Nobody"),
        ("Dr. No", "dr no"),
    ],
)
def test_forms_of_one_word_are_equal(one: str, other: str) -> None:
    assert words(one) == words(other)


@pytest.mark.parametrize(
    ("one", "other"), [("king", "k"), ("speed", "spe"), ("spring", "spr"), ("boss", "bos"), ("bus", "bu"), ("up", "u")]
)
def test_short_words_keep_their_endings(one: str, other: str) -> None:
    assert words(one) != words(other)


def test_words_that_say_nothing_are_left_out() -> None:
    assert content_words("the movie about a shark") == words("shark")
    assert content_words("There was this film where") == ()


def test_a_few_votes_do_not_beat_many() -> None:
    votes = [20000, 9000, 4000, 3]
    typical = typical_votes(votes)
    assert weighted_rating(8.2, 9000, typical) > weighted_rating(10.0, 3, typical)
    assert weighted_rating(8.2, 9000, typical) > weighted_rating(7.5, 20000, typical)


def test_typical_votes_stay_within_bounds() -> None:
    assert typical_votes([]) == 1000
    assert typical_votes([1, 2, 3]) == 50
    assert typical_votes([50000] * 40) == 1000


def test_a_rare_keyword_says_more_than_a_common_one() -> None:
    assert rarity(12, 900_000) > rarity(4000, 900_000) > 0
    assert rarity(0, 900_000) == rarity(5, 900_000)
    assert rarity(10**9, 900_000) == 0


def test_overlap_is_the_share_of_the_clue() -> None:
    assert overlap({"a", "b"}, {"b", "c"}) == 0.5
    assert overlap(set(), {"b"}) == 0
