"""Verify Bign curve parameters and candidate tables.

Usage: python curves/vfyq.py curves/bign-curve256v1.md
Dependency: python -m pip install python-flint
Reference: https://datatracker.ietf.org/doc/html/draft-kalosha-stb-tls13-02
"""

import argparse
import re
import sys
from math import isqrt
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple


RECOMMENDED_SIZES = {256, 384, 512}
# The 8-bit fixture contains parameters only. The 16-bit list uses distinct q.
CANDIDATE_COUNTS = {8: 0, 16: 47, 32: 50, 64: 50, 128: 50, 192: 50,
                    256: 50, 384: 50, 512: 50}
WORD_MASK = (1 << 32) - 1
# Belt S-box from Table 1, also used to initialize the hash state.
BELT_H = bytes.fromhex("""
    B194BAC80A08F53B366D008E584A5DE4
    8504FA9D1BB6C7AC252E72C202FDCE0D
    5BE3D61217B96181FE6786AD716B890B
    5CB0C0FF33C356B835C405AED8E07F99
    E12BDC1AE28257EC703FCCF095EE8DF1
    C1AB76389FE678CAF7C6F860D5BB9C4F
    F33C657B637C306ADD4EA7799EB23D31
    3E98B56E27D3BCCF591E181F4C5AB793
    E9DEE72C8F0C0FA62DDB49F46F739647
    06075316ED247A3739CBA38303A98BF6
    92BD9B1CE5D141015445FBC95E4D0EF2
    682080AA227D642F2687F93490405511
    BE32971343FC9A48A02A885F194B09A1
    7ECDA4D01544AF8CA58450BF66D2E88A
    A2D7465242A8DFB36974C551EB232921
    D4EFD9B43A622875911410EA776CDA1D
""")


class Parameters(NamedTuple):
    bits: int
    p: int
    b: int
    seed: int
    q: int
    y: int


class Candidate(NamedTuple):
    number: int
    seed: int
    q: int
    factors: tuple[tuple[str, int], ...]


def belt_g(word, rotation):
    # Section 3.2.2 substitutes each byte before rotating the resulting word.
    octets = (word & WORD_MASK).to_bytes(4, "little")
    word = int.from_bytes(octets.translate(BELT_H), "little")
    return ((word << rotation) | (word >> (32 - rotation))) & WORD_MASK


def belt_block(block, key):
    # Section 3.2.3 uses 32-bit little-endian words and arithmetic modulo 2^32.
    a, b, c, d = unpack("<4I", block)
    keys = unpack("<8I", key) * 7
    for i in range(8):
        k0, k1, k2, k3, k4, k5, k6 = keys[7 * i:7 * i + 7]
        b ^= belt_g(a + k0, 5)
        c ^= belt_g(d + k1, 21)
        a = (a - belt_g(b + k2, 13)) & WORD_MASK
        e = belt_g(b + c + k3, 21) ^ (i + 1)
        b = (b + e) & WORD_MASK
        c = (c - e) & WORD_MASK
        d = (d + belt_g(c + k4, 13)) & WORD_MASK
        b ^= belt_g(a + k5, 21)
        c ^= belt_g(d + k6, 5)
        a, b, c, d = b, d, a, c
    return pack("<4I", b, d, a, c)


def xor_block(left, right):
    return bytes(x ^ y for x, y in zip(left, right))


def belt_compress(block, state):
    # Section 3.3.1 splits the input into four 16-byte blocks.
    x1, x2 = block[:16], block[16:]
    x3, x4 = state[:16], state[16:]
    mixed = xor_block(x3, x4)
    s = xor_block(belt_block(mixed, block), mixed)
    y1 = xor_block(belt_block(x1, s + x4), x1)
    y2 = xor_block(belt_block(x2, xor_block(s, b"\xff" * 16) + x3), x2)
    return s, y1 + y2


def belt_hash(message):
    # Section 3.3.2 pads the last block and hashes the original bit length.
    checksum, state = bytes(16), BELT_H[:32]
    for offset in range(0, len(message), 32):
        block = message[offset:offset + 32].ljust(32, b"\0")
        partial, state = belt_compress(block, state)
        checksum = xor_block(checksum, partial)
    bit_length = (8 * len(message)).to_bytes(16, "little")
    return belt_compress(bit_length + checksum, state)[1]


def read_curve(path):
    # Keep leading indentation to distinguish document structure from code blocks.
    # Skip blank lines and retain line numbers for parse errors.
    lines = iter((number, line.rstrip())
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                 if line.strip())

    def read(pattern, expected):
        number, line = next(lines, (None, ""))
        match = re.fullmatch(pattern, line)
        if match is None:
            location = "end of file" if number is None else f"line {number}"
            raise ValueError(f"{location}: expected {expected}")
        return match

    def read_hex(name, width):
        # Hex fields in the parameter and candidate blocks encode little-endian bytes.
        token = read(rf"{name}\s*=\s*0x([0-9a-fA-F]{{{2 * width}}})",
                     f"{name} as {width} hexadecimal bytes")[1]
        return int.from_bytes(bytes.fromhex(token), "little")

    bits = int(read(r"# bign-curve([0-9]+)v1", "a Bign curve title")[1])
    if bits not in CANDIDATE_COUNTS:
        raise ValueError(f"unsupported curve size: {bits}")
    width = bits // 8
    read(r"## Parameters", "the Parameters heading")
    read("```", "the opening parameter fence")
    p = read_hex("p", width)
    read(r"a\s*=\s*p\s*-\s*3", "a = p - 3")
    b = read_hex("b", width)
    seed = read_hex("seed", 8)
    q = read_hex("q", width)
    y = read_hex("yG", width)
    read("```", "the closing parameter fence")

    count = CANDIDATE_COUNTS[bits]
    rows = []
    if count:
        # Record the seed and factor labels that each numbered section must match.
        suffix = " with different q" if bits == 16 else ""
        read(f"## The first {count} curves{suffix}", "the candidate table heading")
        read(r"\|\s*\\#\s*\|\s*seed \(num\)\s*\|\s*seed\s*\|"
             r"\s*gpf\(q - 1\)\s*\|\s*gpf\(q \+ 1\)\s*\|", "the candidate columns")
        read(r"\|(?:\s*:?-+:?\s*\|){5}", "the table separator")
        previous_seed = -1
        for number in range(1, count + 1):
            row = read(r"\|\s*([1-9][0-9]*)\s*\|\s*([0-9]+)\s*\|\s*([0-9a-fA-F]{16})\s*\|"
                       r"\s*([pc][1-9][0-9]*)\s*\|\s*([pc][1-9][0-9]*)\s*\|",
                       f"candidate table row {number}")
            row_number, decimal_seed, hex_seed, minus, plus = row.groups()
            candidate_seed = int.from_bytes(bytes.fromhex(hex_seed), "little")
            if int(row_number) != number:
                raise ValueError(f"candidate table: expected row number {number}")
            if int(decimal_seed) != candidate_seed:
                raise ValueError(f"candidate {number}: decimal and hexadecimal seeds differ")
            if candidate_seed <= previous_seed:
                raise ValueError(f"candidate {number}: seeds must be strictly increasing")
            rows.append((candidate_seed, (minus, plus)))
            previous_seed = candidate_seed
        # Cross-check the prose summary against the table and the published parameters.
        summary = read(r"best(?: q)?: #([1-9][0-9]*) \(([pc][0-9]+), ([pc][0-9]+)\), ([0-9]+) digits",
                       "the best-candidate summary")
        best, minus, plus, digits = summary.groups()
        best = int(best)
        if not 1 <= best <= count or rows[best - 1] != (seed, (minus, plus)) or int(digits) != len(str(q)):
            raise ValueError("the best-candidate summary disagrees with the table or Parameters")

    # Read exactly one detailed section per row, in the same order as the table.
    candidates = []
    for number, (table_seed, labels) in enumerate(rows, 1):
        read(f"### {number}", f"the heading for candidate {number}")
        read("```", f"the opening fence for candidate {number}")
        if read_hex("seed", 8) != table_seed:
            raise ValueError(f"candidate {number}: section seed differs from the table")
        order = int(read(r"q\s*=\s*([1-9][0-9]*)", f"q for candidate {number}")[1])
        factors = []
        for label in labels:
            # The number in a factor label is its decimal digit count.
            digits = read(rf"{label}\s*=\s*([1-9][0-9]*)",
                          f"{label} for candidate {number}")[1]
            if len(digits) != int(label[1:]):
                raise ValueError(f"candidate {number}: wrong decimal length for {label}")
            factors.append((label, int(digits)))
        read("```", f"the closing fence for candidate {number}")
        candidates.append(Candidate(number, table_seed, order, tuple(factors)))

    extra = next(lines, None)
    if extra is not None:
        raise ValueError(f"line {extra[0]}: unexpected content after the last record")
    if bits == 16 and len({candidate.q for candidate in candidates}) != count:
        raise ValueError("the 16-bit candidate orders must be distinct")
    return Parameters(bits, p, b, seed, q, y), candidates


def isprime(number):
    # FLINT proves primality for the large integers used by the recommended curves.
    try:
        from flint import fmpz
    except ImportError as error:
        raise ValueError("primality proofs require python-flint (python -m pip install python-flint)") from error
    return bool(fmpz(number).is_prime())


def add_points(left, right, p, a):
    # None denotes the point at infinity. All affine coordinates are reduced mod p.
    if left is None:
        return right
    if right is None:
        return left
    x1, y1 = left
    x2, y2 = right
    if x1 == x2:
        if (y1 + y2) % p == 0:
            return None
        slope = (3 * x1 * x1 + a) * pow(2 * y1, -1, p) % p
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, p) % p
    x = (slope * slope - x1 - x2) % p
    return x, (slope * (x1 - x) - y1) % p


def multiply_point(point, multiplier, p, a):
    # Double-and-add processes one bit of the scalar per iteration.
    result = None
    while multiplier:
        if multiplier & 1:
            result = add_points(result, point, p, a)
        point = add_points(point, point, p, a)
        multiplier >>= 1
    return result


def verify_curve(bits, p, seed, q, location):
    # Check the draft's size, primality, lower bound and embedding degree conditions on q.
    if not (1 << (bits - 1)) < q < (1 << bits) or q == p or not isprime(q):
        raise ValueError(f"{location}: q must be prime, in range, and different from p")
    if q <= p - (1 << (bits // 2 + 1)):
        raise ValueError(f"{location}: q violates the lower bound in section 5.2")
    if any(pow(p, m, q) == 1 for m in range(1, 51)):
        raise ValueError(f"{location}: embedding degree must exceed 50")

    a = p - 3
    width = bits // 8
    prefix = p.to_bytes(width, "little") + a.to_bytes(width, "little")
    # Section 5.2 derives b from separate hashes for seed and its 64-bit successor.
    # Int2Bin wraps the increment modulo 2^64 (Section 2.2).
    next_seed = (seed + 1) % (1 << 64)
    hashes = belt_hash(prefix + seed.to_bytes(8, "little"))
    hashes += belt_hash(prefix + next_seed.to_bytes(8, "little"))
    b = int.from_bytes(hashes, "little") % p
    # The discriminant must be nonzero for the curve to be nonsingular.
    if b == 0 or (4 * a**3 + 27 * b**2) % p == 0:
        raise ValueError(f"{location}: invalid coefficient b or singular curve")
    # With p congruent to 3 modulo 4, this exponent gives a candidate square root of b.
    # Validate the root before using it as the y-coordinate of G = (0, y).
    y = pow(b, (p + 1) // 4, p)
    if y * y % p != b:
        raise ValueError(f"{location}: b is not a quadratic residue")
    if multiply_point((0, y), q, p, a) is not None:
        raise ValueError(f"{location}: qG is not the point at infinity")
    # Since G is affine and q is prime, qG = O gives G order q.
    # If the Hasse upper bound is below 2q, the only possible group order is q.
    if 2 * q <= p + 1 + isqrt(4 * p):
        raise ValueError(f"{location}: the Hasse bound does not certify group order q")
    return b, y


def verify_factors(candidate):
    # Check the two divisors in table order, first for q - 1 and then for q + 1.
    bounds = []
    for offset, (label, value) in zip((-1, 1), candidate.factors):
        quotient, remainder = divmod(candidate.q + offset, value)
        if value < 2 or remainder:
            raise ValueError(f"candidate {candidate.number}: {label} is not a divisor of q {offset:+d}")
        # A p label claims a prime divisor. A c label claims a composite divisor.
        if isprime(value) != label.startswith("p"):
            raise ValueError(f"candidate {candidate.number}: wrong primality for {label}")
        # Every prime factor divides either the supplied divisor or its cofactor.
        bounds.append(max(value, quotient))
    # The smaller of the two bounds caps min(gpf(q - 1), gpf(q + 1)).
    return min(bounds)


def verify_file(path):
    parameters, candidates = read_curve(path)
    if candidates:
        print(f"PASS: Markdown structure, parameter block, and {len(candidates)} candidate sections", flush=True)
    else:
        print("PASS: Markdown structure and parameter block (parameters-only file)", flush=True)

    bits, p, b, seed, q, y = parameters
    limit = 1 << bits
    if not limit // 2 < p < limit or p % 4 != 3 or not isprime(p):
        raise ValueError("p must be prime, in range, and congruent to 3 modulo 4")
    print("PASS: Field modulus p (size, primality, and p mod 4)", flush=True)

    # For Appendix A, check for a larger prime in the required residue class.
    if bits in RECOMMENDED_SIZES:
        if any(isprime(n) for n in range(limit - 1, p, -4)):
            raise ValueError("p is not the largest prime congruent to 3 modulo 4 in range")
        print("PASS: Appendix A field modulus selection", flush=True)

    if verify_curve(bits, p, seed, q, "Parameters") != (b, y):
        raise ValueError("Parameters: published b or yG differs from the value derived from seed")
    print("PASS: Published curve (seed-derived b and G, and group order q)", flush=True)
    if not candidates:
        return
    selected = next((candidate for candidate in candidates if candidate.seed == seed), None)
    if selected is None or selected.q != q:
        raise ValueError("Parameters: the published seed and q must match a candidate")
    factor_labels = ", ".join(label for label, _ in selected.factors)
    print(
        f"PASS: Best-candidate summary matches the table and Parameters "
        f"[#{selected.number} ({factor_labels}), {len(str(q))} digits]",
        flush=True,
    )

    upper_bounds = {}
    for candidate in candidates:
        # The published candidate already passed the curve checks above.
        if candidate != selected:
            verify_curve(bits, p, candidate.seed, candidate.q, f"candidate {candidate.number}")
        upper_bounds[candidate.number] = verify_factors(candidate)
    print(f"PASS: {len(candidates)} candidate curves, group orders, and divisors of q - 1 and q + 1", flush=True)

    # Apply the Appendix A criterion to every table with a published best candidate.
    # The two proven prime divisors give a lower bound on its score.
    if any(not label.startswith("p") for label, _ in selected.factors):
        raise ValueError(f"candidate {selected.number}: two prime divisors are needed to certify the selection")
    score = min(value for _, value in selected.factors)
    for number, bound in upper_bounds.items():
        if number != selected.number and bound > score:
            raise ValueError(f"candidate {number}: its upper bound exceeds the published candidate's lower bound")
    selection_check = "Appendix A selection" if bits in RECOMMENDED_SIZES else "Best-candidate selection"
    print(f"PASS: {selection_check} (candidate #{selected.number} among the listed curves)", flush=True)
    # TODO: Reproduce the Appendix A search from seed 0 to check for qualifying
    # seeds omitted before the 50th listed candidate.


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("curve", type=Path, help="Markdown file with Bign curve parameters")
    path = parser.parse_args().curve
    print(f"Verifying {path}", flush=True)
    try:
        verify_file(path)
    except (OSError, ValueError) as error:
        print(f"FAIL: {path}: {error}", file=sys.stderr)
        return 1
    print("PASS: Verification complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
