"""Parse original visible water and tool readings without a strategy."""
import re

from .shift import Review

GRADES = ('沟渠水', '铁锈水', '幽灵水', '基础水', '优质水', '纯水')


def plain(text):
    return re.sub(r'<[^>]+>', '', text or '').strip()


def single_pattern(pattern, text):
    hits = re.findall(pattern, plain(text))
    if len(hits) != 1:
        raise Review('missing_or_ambiguous_native_water_reading')
    return hits[0]


def volume(text):
    amount, capacity = map(int, single_pattern(r'(\d+)\s*m[lL]\s*/\s*(\d+)\s*m[lL]', text))
    if not 0 <= amount <= capacity or capacity <= 0:
        raise Review('invalid_native_water_volume')
    return amount, capacity


def durability(text):
    now, maximum = map(int, single_pattern(r'耐久度[：:]\s*(\d+)\s*/\s*(\d+)', text))
    if not 0 <= now <= maximum or maximum <= 0:
        raise Review('invalid_native_water_durability')
    return now, maximum


def grade(text, *, labelled=False):
    text = plain(text)
    prefix = r'(?:\[\s*(?:已贴标|标签)\s*\]|(?:已贴标|标签)[：:])' if labelled else r'(?:\[\s*已检测\s*\]|已检测[：:])'
    m = re.fullmatch(r'(?:'+prefix+r'\s*)?('+'|'.join(GRADES)+r')', text)
    return m[1] if m else None
