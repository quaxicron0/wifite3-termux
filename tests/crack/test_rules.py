"""Hashcat-style rule engine and SSID split/candidate generation."""
from pathlib import Path

from wifit3.crack import rules
from wifit3.crack.passwords import ssid_variants


def test_rule_ops():
    assert rules.apply_rule("Joe", ":") == "Joe"
    assert rules.apply_rule("Joe", "l") == "joe"
    assert rules.apply_rule("joe", "u") == "JOE"
    assert rules.apply_rule("joe", "c") == "Joe"
    assert rules.apply_rule("joe", "r") == "eoj"
    assert rules.apply_rule("joe", "d") == "joejoe"
    assert rules.apply_rule("joe", "$1") == "joe1"
    assert rules.apply_rule("joe", "^!") == "!joe"
    assert rules.apply_rule("joe", "sj4") == "4oe"
    assert rules.apply_rule("joe", "T0") == "Joe"
    assert rules.apply_rule("joe", "D1") == "je"
    assert rules.apply_rule("joe", "i0!") == "!joe"
    assert rules.apply_rule("joe", "<2") == "jo"
    assert rules.apply_rule("joe", ">1") == "oe"
    assert rules.apply_rule("joe", "*") == "j03"


def test_best66_rules_parse_and_apply():
    path = Path(__file__).resolve().parents[2] / "src/wifit3/crack/assets/best66.rule"
    parsed = rules.load_rules(path)
    assert len(parsed) >= 55
    out = list(rules.apply_rules(["joe", "doe"], parsed))
    assert "joe" in out
    assert "JOE" in out
    assert "eoj" in out
    assert "joe1" in out


def test_ssid_split_rules_joe_doe():
    variants = set(ssid_variants("Joe Doe"))
    # Each word alone is too short for a WPA PSK, so it appears with rules/suffixes,
    # both words appear separately and joined in both orders.
    for candidate in ("joe12345", "doe12345", "joedoe123", "joe_doe123",
                      "doe_joe123", "JoeDoe2026"):
        assert candidate in variants, candidate
