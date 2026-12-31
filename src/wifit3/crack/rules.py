"""Hashcat-compatible mangling rules (subset) for WPA passphrase generation.

Supports the common single-word operations from hashcat's rule files:
`: l u c C t r d f { } 0-9 $c ^c sxy Tn Dn iNc oNc [ ] * q`
Comments/blank lines and unsupported lines are skipped. Used to expand SSID
tokens and small wordlists with best66/leetspeak/specific rules before the big
wordlists run.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Iterator

_LEET = str.maketrans({"a": "4", "e": "3", "i": "1", "o": "0", "s": "5"})


def parse_rules(text: str) -> list[str]:
    """Return supported hashcat rule lines, deduped, in order."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if line.startswith("@"):  # rule file include: not supported
            continue
        if line in seen or not _supported(line):
            continue
        seen.add(line)
        out.append(line)
    return out


def load_rules(path: Path) -> list[str]:
    return parse_rules(path.read_text(encoding="utf-8", errors="ignore"))


def _supported(rule: str) -> bool:
    i = 0
    n = len(rule)
    while i < n:
        c = rule[i]
        if c in ":luctrdf{}[]*q><":
            i += 1
        elif c in "0123456789":
            i += 1
        elif c == " ":
            i += 1
        elif c in "OY":
            if i + 1 >= n:
                return False
            i += 2
        elif c in "sTD":
            if i + 1 >= n:
                return False
            if c == "s" and i + 2 >= n:
                return False
            i += 3 if c == "s" else 2
        elif c in "$^io":
            if i + 1 >= n:
                return False
            i += 2
        else:
            return False
    return True


def apply_rule(word: str, rule: str) -> str | None:
    """Apply one hashcat rule to ``word``; None when a positional op is out of range."""
    w = word
    i = 0
    n = len(rule)
    while i < n:
        c = rule[i]
        if c == ":":
            pass
        elif c == "l":
            w = w.lower()
        elif c == "u":
            w = w.upper()
        elif c == "c":
            w = w[:1].upper() + w[1:].lower()
        elif c == "C":
            w = w[:1].lower() + w[1:].upper()
        elif c == "t":
            w = w.swapcase()
        elif c == "r":
            w = w[::-1]
        elif c == "d":
            w = w + w
        elif c == "q":
            w = "".join(ch * 2 for ch in w)
        elif c == "f":
            w = w + w[::-1]
        elif c == "{":
            w = w[1:] + w[:1] if w else w
        elif c == "}":
            w = w[-1:] + w[:-1] if w else w
        elif c == "[":
            w = w[1:] if w else w
        elif c == "]":
            w = w[:-1] if w else w
        elif c == "*":
            w = w.translate(_LEET)
        elif c == "<":
            w = w[:int(rule[i + 1])]
            i += 1
        elif c == ">":
            w = w[int(rule[i + 1]):]
            i += 1
        elif c == "O":
            p = int(rule[i + 1]) % max(len(w), 1)
            w = w[p:] + w[:p]
            i += 1
        elif c == "Y":
            p = int(rule[i + 1]) % max(len(w), 1)
            w = w[-p:] + w[:-p] if p else w
            i += 1
        elif "0" <= c <= "9":
            w = w[:int(c)]
        elif c == "T":
            p = int(rule[i + 1])
            if p < len(w):
                w = w[:p] + w[p].swapcase() + w[p + 1:]
            i += 1
        elif c == "D":
            p = int(rule[i + 1])
            if p >= len(w):
                return None
            w = w[:p] + w[p + 1:]
            i += 1
        elif c in "$^":
            w = w + rule[i + 1] if c == "$" else rule[i + 1] + w
            i += 1
        elif c == "s":
            w = w.replace(rule[i + 1], rule[i + 2])
            i += 2
        elif c in "io":
            p = int(rule[i + 1])
            ch = rule[i + 2]
            if p > len(w):
                return None
            w = (w[:p] + ch + w[p:]) if c == "i" else (w[:p] + ch + w[p + 1:])
            i += 2
        elif c == " ":
            pass
        i += 1
    return w


def apply_rules(words: Iterable[str], rules: Iterable[str]) -> Iterator[str]:
    """Yield every distinct rule-transformed word (validated by caller)."""
    seen: set[str] = set()
    rules = list(rules)
    for word in words:
        for rule in rules:
            candidate = apply_rule(word, rule)
            if candidate is not None and candidate not in seen:
                seen.add(candidate)
                yield candidate
