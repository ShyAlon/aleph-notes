"""Recognize cosmetic-only suggestions without erasing word boundaries."""
import re
import unicodedata

QUOTES = frozenset("'\"‘’“”׳״")


def wording(text):
    text=unicodedata.normalize('NFC',text).casefold()
    normalized=''.join('' if c in QUOTES else ' ' if unicodedata.category(c).startswith('P') else c for c in text)
    return tuple(re.findall(r'[^\W_]+|[^\w\s]',normalized))


def cosmetic(proposal):
    return (not proposal['blocked'] and proposal['original']!=proposal['proposed']
            and wording(proposal['original'])==wording(proposal['proposed']))


def bulk_eligible(proposal):
    return (proposal['decision']=='pending' and not proposal['blocked']
            and proposal['original']!=proposal['proposed'] and not cosmetic(proposal))
