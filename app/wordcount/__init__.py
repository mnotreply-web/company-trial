"""Count lines, words and characters, like `wc`."""


def count(text):
    """Return (lines, words, chars): newlines, whitespace-separated words, characters."""
    return text.count("\n"), len(text.split()), len(text)
