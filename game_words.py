"""Skribble word bank.

Every word here has a line icon in word_icons.py (shown on its card, drawer only).
To add a word, add it to a list below AND draw its icon in word_icons.py.
Each difficulty needs at least 6 words.
"""
import random

from services.admin_store import DEFAULT_CONFIG, get_words

WORDS = DEFAULT_CONFIG["words"]

TONES = ["coral", "purple", "blue", "green", "pink", "gold"]


def pick_words(difficulty, exclude=(), count=6):
    """Pick `count` random words for a round, skipping words already used this game."""
    bank = get_words().get(difficulty)
    if not bank:
        raise ValueError(f"No word bank is configured for difficulty '{difficulty}'.")
    pool = [w for w in bank if w not in exclude]
    if len(pool) < count:          # ran out of fresh words: allow repeats
        pool = bank
    chosen = random.sample(pool, count)
    return [{"word": word, "tone": TONES[i % len(TONES)]} for i, word in enumerate(chosen)]


def answer_options(difficulty, word, count=4):
    """The real word plus wrong answers from the same difficulty, shuffled."""
    bank = get_words().get(difficulty)
    if not bank:
        raise ValueError(f"No word bank is configured for difficulty '{difficulty}'.")
    others = [w for w in bank if w != word]
    options = random.sample(others, count - 1) + [word]
    random.shuffle(options)
    return options
