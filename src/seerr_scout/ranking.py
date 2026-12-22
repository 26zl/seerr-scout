"""Scores for lists of titles. Pure functions, so they can be read and tested alone."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Set
from statistics import median

MEAN_RATING = 6.6
# How much a title gains when its name or plot mentions the theme. TMDB's keywords have no
# weight of their own: a film with one scene at Christmas carries the same keyword as Home Alone.
MENTION_BONUS = 0.5

_WORD = re.compile(r"[^\W_]+")
# What stands between single letters, so that "S.W.A.T.", "M*A*S*H" and "J. J. Abrams" are SWAT, MASH and JJ Abrams.
_INITIALS = re.compile(r"(?<=\b[^\W\d_])(?:\. ?|\*)(?=[^\W\d_]\b)")
# -ing and -ed go when a vowel remains before them, and a doubled consonant with them.
_ENDING = re.compile(r"^(\w*[aeiouy]\w*?([bdgmnprt]?))(?:\2)(?:ing|(?<!e)ed)$")
_IRREGULAR = {
    "children": "child",
    "men": "man",
    "mice": "mouse",
    "thieves": "thief",
    "wives": "wife",
    "wolves": "wolf",
    "women": "woman",
}
_LETTERS = str.maketrans({"ø": "o", "æ": "ae", "ð": "d", "þ": "th", "ł": "l", "đ": "d", "ß": "ss"})


def words(text: str) -> tuple[str, ...]:
    """Lower-case words without accents or endings, so that 'Zombies' equals 'zombie'."""
    split = unicodedata.normalize("NFKD", text.lower().translate(_LETTERS))
    plain = "".join(char for char in split if not unicodedata.combining(char))
    plain = _INITIALS.sub("", plain.replace("'", "").replace("\u2019", ""))
    return tuple(_stem(word) for word in _WORD.findall(plain))


def content_words(text: str) -> tuple[str, ...]:
    return tuple(word for word in words(text) if word not in _COMMON)


def _stem(word: str) -> str:
    """A rough stem: 'zombies' and 'zombie', 'dancing' and 'dance' or 'families' and 'family' become one."""
    word = _IRREGULAR.get(word, word)
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "i"
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    word = _ENDING.sub(r"\1", word)
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    return word[:-1] + "i" if len(word) > 2 and word.endswith("y") else word


_COMMON = frozenset(
    words(
        """
        a about after an and are as at be but by for from has have he her him his in into is it its movie film
        no not of on one or out over series she show some that the their them there they this to tv up was what
        when where which while who whose with you
        """
    )
)


def typical_votes(votes: Iterable[int]) -> float:
    """The number of votes at which a title's own average counts as much as the common mean."""
    most = sorted(votes, reverse=True)[:40]
    return min(1000.0, max(50.0, median(most))) if most else 1000.0


def weighted_rating(average: float, votes: int, typical: float) -> float:
    """A rating that a handful of enthusiastic votes cannot carry to the top."""
    return (votes * average + typical * MEAN_RATING) / (votes + typical)


def rarity(matches: int, total: int) -> float:
    """How much a clue tells: a keyword few titles carry says more than a common one."""
    return math.log(total / max(5, min(matches, total)))


def overlap(clue: Set[str], text: Set[str]) -> float:
    """The share of a clue's words found in a text, from 0 to 1."""
    return len(clue & text) / len(clue) if clue else 0.0
