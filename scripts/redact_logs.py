#!/usr/bin/env python3
"""
Simple public-safe log redaction helper.

This script is intentionally conservative and demo-oriented.
It replaces obvious sensitive patterns with placeholders.
"""

import re
import sys
from pathlib import Path


PATTERNS = [
    (re.compile(r'\b\d{5,}\b'), '[REDACTED_NUMBER]'),
    (re.compile(r'([A-Za-z0-9_./-]*bot[A-Za-z0-9_./-]*)', re.IGNORECASE), '[REDACTED_BOT_REF]'),
    (re.compile(r'([A-Za-z0-9_-]{24,})'), '[REDACTED_TOKEN_LIKE]'),
    (re.compile(r'[\w\.-]+@[\w\.-]+\.\w+'), '[REDACTED_EMAIL]'),
    (re.compile(r'https?://[^\s]+'), '[REDACTED_URL]'),
]


def redact_text(text: str) -> str:
    result = text
    for pattern, replacement in PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit('Usage: python redact_logs.py <input_file> <output_file>')

    input_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])

    raw = input_path.read_text(encoding='utf-8')
    cleaned = redact_text(raw)
    output_path.write_text(cleaned, encoding='utf-8')

    print(f'Redacted log written to: {output_path}')


if __name__ == '__main__':
    main()
