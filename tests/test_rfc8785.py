"""RFC 8785 bytes for values with fractions (aimarket_hub/rfc8785.py), which the receipt binding
uses from version 3 on. The number table is Appendix B of the RFC, copied from its text."""

from __future__ import annotations

import json
import random
import shutil
import struct
import subprocess

import pytest

from aimarket_hub import rfc8785

# IEEE 754 bits -> JSON representation; None where the RFC says the value is not JSON.
APPENDIX_B = [
    ("0000000000000000", "0"),
    ("8000000000000000", "0"),
    ("0000000000000001", "5e-324"),
    ("8000000000000001", "-5e-324"),
    ("7fefffffffffffff", "1.7976931348623157e+308"),
    ("ffefffffffffffff", "-1.7976931348623157e+308"),
    ("4340000000000000", "9007199254740992"),
    ("c340000000000000", "-9007199254740992"),
    ("4430000000000000", "295147905179352830000"),
    ("7fffffffffffffff", None),
    ("7ff0000000000000", None),
    ("44b52d02c7e14af5", "9.999999999999997e+22"),
    ("44b52d02c7e14af6", "1e+23"),
    ("44b52d02c7e14af7", "1.0000000000000001e+23"),
    ("444b1ae4d6e2ef4e", "999999999999999700000"),
    ("444b1ae4d6e2ef4f", "999999999999999900000"),
    ("444b1ae4d6e2ef50", "1e+21"),
    ("3eb0c6f7a0b5ed8c", "9.999999999999997e-7"),
    ("3eb0c6f7a0b5ed8d", "0.000001"),
    ("41b3de4355555553", "333333333.3333332"),
    ("41b3de4355555554", "333333333.33333325"),
    ("41b3de4355555555", "333333333.3333333"),
    ("41b3de4355555556", "333333333.3333334"),
    ("41b3de4355555557", "333333333.33333343"),
    ("becbf647612f3696", "-0.0000033333333333333333"),
    ("43143ff3c1cb0959", "1424953923781206.2"),
]


def _double(bits_hex: str) -> float:
    return struct.unpack(">d", bytes.fromhex(bits_hex))[0]


@pytest.mark.parametrize("bits,want", APPENDIX_B)
def test_the_number_samples_of_the_rfc(bits, want):
    if want is None:
        with pytest.raises(rfc8785.NotIJson):
            rfc8785.es_number(_double(bits))
    else:
        assert rfc8785.es_number(_double(bits)) == want


def test_the_example_of_the_rfc_section_3_2_3_sorts_by_utf16_code_units():
    # The property names of RFC 8785 section 3.2.3, in the order the RFC says they sort.
    value = {"\u20ac": "Euro Sign", "\r": "Carriage Return", "\ufb33": "Hebrew Letter Dalet With Dagesh",
             "1": "One", "\U0001f600": "Emoji: Grinning Face", "\u0080": "Control", "\u00f6": "Latin Small Letter O With Diaeresis"}
    text = rfc8785.canonicalize(value).decode()
    order = [json.loads(part) for part in
             ['"' + key + '"' for key in ("\\r", "1", "\u0080", "\u00f6", "\u20ac", "\U0001f600", "\ufb33")]]
    assert list(json.loads(text)) == order
    # Code-point order would put the emoji last: that is the difference the rule exists for.
    assert sorted(value) != order


def test_strings_numbers_and_literals_are_written_as_the_rfc_says():
    value = {"numbers": [333333333.33333329, 1e30, 4.50, 2e-3, 0.000000000000000000000000001],
             "string": "\u20ac$\u000f\nA'B\"\\\\\"/", "literals": [None, True, False]}
    # The serialized form of RFC 8785 section 3.2.2 for the same data.
    assert rfc8785.canonicalize(value).decode() == (
        '{"literals":[null,true,false],"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
        '"string":"\u20ac$\\u000f\\nA\'B\\"\\\\\\\\\\"/"}')


def test_a_whole_float_and_the_integer_have_the_same_bytes():
    """`21.0` reaches a JavaScript client as 21; version 3 digests must not tell them apart."""
    assert rfc8785.canonicalize({"t": 21.0}) == rfc8785.canonicalize({"t": 21}) == b'{"t":21}'
    assert rfc8785.canonicalize(-0.0) == b"0"


@pytest.mark.parametrize("value", [
    2 ** 53, -(2 ** 53), 10 ** 18 + 1, float("nan"), float("inf"), "\ud800", {"\udc00": 1},
    {1: "a"}, {"when": object()}, b"bytes",
])
def test_a_value_outside_i_json_is_refused_not_narrowed(value):
    with pytest.raises(rfc8785.NotIJson):
        rfc8785.canonicalize({"x": [value]} if not isinstance(value, dict) else value)


def test_the_largest_safe_integers_are_kept():
    assert rfc8785.canonicalize([2 ** 53 - 1, -(2 ** 53 - 1)]) == b"[9007199254740991,-9007199254740991]"


def test_a_value_nested_too_deeply_is_refused_not_a_crash():
    value: list = []
    for _ in range(100_000):
        value = [value]
    with pytest.raises(rfc8785.NotIJson):
        rfc8785.canonicalize(value)


def test_without_fractions_the_bytes_equal_the_ecosystems_canonicalizer():
    """`awr.jcs` signs the hub's own documents and refuses fractions; where both apply they
    must agree, or one hub would have two RFC 8785s."""
    awr = pytest.importorskip("awr")
    value = {"b": [1, -2, 0, True, None, "x\ty", {"\U0001f600": 1, "\ufb33": 2, "a": ""}], "a": "\u00e9\u20ac"}
    assert rfc8785.canonicalize(value) == awr.jcs.canonicalize(value)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node as the ECMAScript reference")
def test_numbers_agree_with_v8_on_random_doubles():
    """The check RFC 8785 Appendix B recommends: V8 as the live reference."""
    rnd = random.Random(8785)
    bits = [b for b in (rnd.getrandbits(64) for _ in range(20_000)) if (b >> 52) & 0x7FF != 0x7FF]
    for base in (1e21, 1e-6, 1e-7, 2.0 ** 53, 1.0):  # where the layout changes
        centre = struct.unpack(">Q", struct.pack(">d", base))[0]
        bits += [centre + d for d in range(-50, 51)]
    script = ("const b=require('fs').readFileSync(0,'utf8').trim().split('\\n');const v=new DataView(new ArrayBuffer(8));"
              "process.stdout.write(b.map(h=>{v.setBigUint64(0,BigInt('0x'+h));return String(v.getFloat64(0));}).join('\\n'));")
    want = subprocess.run(["node", "-e", script], input="\n".join("%016x" % b for b in bits),
                          capture_output=True, text=True, check=True, timeout=60).stdout.split("\n")
    got = [rfc8785.es_number(struct.unpack(">d", struct.pack(">Q", b))[0]) for b in bits]
    assert got == want
