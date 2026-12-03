# cspell:words biala zolta brazowa zoltym brazowym
"""Canonical naming and classification helpers for AGRO bag labels."""
from __future__ import annotations

import re

_LABEL_PREFIX_RE = re.compile(r'^etykiet[ay]?\s*[-:]?\s*', re.IGNORECASE)
_WHITESPACE_RE = re.compile(r'\s+')
_STRIPE_COLOR_ALIASES = {
    'biala': 'biała',
    'zolta': 'żółta',
    'brazowa': 'brązowa',
    'biała z paskiem czerwonym': 'czerwona',
    'biala z paskiem czerwonym': 'czerwona',
    'biała z paskiem żółtym': 'żółta',
    'biala z paskiem zoltym': 'żółta',
    'biała z paskiem zoltym': 'żółta',
    'biała z paskiem brązowym': 'brązowa',
    'biala z paskiem brazowym': 'brązowa',
    'biała z paskiem brazowym': 'brązowa',
    'biała z paskiem fioletowym': 'fioletowa',
    'biala z paskiem fioletowym': 'fioletowa',
    'biała z paskiem zielonym': 'zielona',
    'biala z paskiem zielonym': 'zielona',
    'biała z paskiem niebieskim': 'niebieska',
    'biala z paskiem niebieskim': 'niebieska',
    'biała z paskiem czarnym': 'czarna',
    'biala z paskiem czarnym': 'czarna',
}


def is_label_packaging(name: str | None, packaging_type: str | None = None) -> bool:
    """Return True strictly when packaging item represents a bag label (Etykieta)."""
    name_lc = str(name or '').strip().lower()
    type_lc = str(packaging_type or '').strip().lower()
    return 'etykiet' in name_lc or 'etykiet' in type_lc


def normalize_label_key(name: str | None) -> str:
    """Normalize a warehouse or legacy dictionary label name to a shared comparison key."""
    cleaned = _WHITESPACE_RE.sub(' ', str(name or '').strip())
    if not cleaned:
        return ''
    stripped = _LABEL_PREFIX_RE.sub('', cleaned).strip()
    target = (stripped if stripped else cleaned).lower()
    return _STRIPE_COLOR_ALIASES.get(target, target)


def format_label_display_name(name: str | None) -> str:
    """Ensure a human-readable Polish label display name starts with Etykieta."""
    cleaned = _WHITESPACE_RE.sub(' ', str(name or '').strip())
    if not cleaned:
        return ''
    if cleaned.lower().startswith('etykiet'):
        return cleaned
    return f'Etykieta {cleaned}'
