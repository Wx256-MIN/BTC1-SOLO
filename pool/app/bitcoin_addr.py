"""Bitcoin address decoding, BIP-34/SegWit serialization, and PoW target helpers."""

from __future__ import annotations

import hashlib
import struct

BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BASE58_MAP = {ch: idx for idx, ch in enumerate(BASE58_ALPHABET)}

BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BECH32_MAP = {ch: idx for idx, ch in enumerate(BECH32_CHARSET)}
BECH32_CONST = 1
BECH32M_CONST = 0x2BC830A3

DIFF1_TARGET = 0x00000000FFFF0000000000000000000000000000000000000000000000000000


def double_sha256(data: bytes) -> bytes:
    """Compute SHA-256 twice."""
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def encode_varint(n: int) -> bytes:
    """Encode a non-negative integer as a Bitcoin compactSize varint."""
    if n < 0:
        raise ValueError("varint must be non-negative")
    if n < 0xFD:
        return bytes((n,))
    if n <= 0xFFFF:
        return b"\xfd" + struct.pack("<H", n)
    if n <= 0xFFFFFFFF:
        return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)


def encode_pushdata(data: bytes) -> bytes:
    """Encode arbitrary bytes as a canonical Bitcoin Script push."""
    length = len(data)
    if length <= 75:
        return bytes((length,)) + data
    if length <= 0xFF:
        return b"\x4c" + bytes((length,)) + data
    if length <= 0xFFFF:
        return b"\x4d" + struct.pack("<H", length) + data
    return b"\x4e" + struct.pack("<I", length) + data


def encode_bip34_height(height: int) -> bytes:
    """Encode block height using canonical CScriptNum rules for BIP-34."""
    if height < 0:
        raise ValueError("block height must be non-negative")
    if height == 0:
        return b"\x00"
    if 1 <= height <= 16:
        return bytes((0x50 + height,))
    raw = bytearray()
    val = height
    while val > 0:
        raw.append(val & 0xFF)
        val >>= 8
    if raw[-1] & 0x80:
        raw.append(0x00)
    return encode_pushdata(bytes(raw))


def _b58decode_check(addr: str) -> bytes:
    num = 0
    for ch in addr:
        if ch not in BASE58_MAP:
            raise ValueError("Invalid Base58 character in address")
        num = num * 58 + BASE58_MAP[ch]
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    pad = len(addr) - len(addr.lstrip("1"))
    full = b"\x00" * pad + raw
    if len(full) < 5:
        raise ValueError("Base58 address too short")
    payload, checksum = full[:-4], full[-4:]
    if double_sha256(payload)[:4] != checksum:
        raise ValueError("Invalid Base58Check checksum")
    return payload


def _bech32_polymod(values: list[int]) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for value in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ value
        for i in range(5):
            chk ^= gen[i] if ((top >> i) & 1) else 0
    return chk


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _convertbits(data: list[int], frombits: int, tobits: int, pad: bool = True) -> list[int]:
    acc = 0
    bits = 0
    ret: list[int] = []
    maxv = (1 << tobits) - 1
    max_acc = (1 << (frombits + tobits - 1)) - 1
    for value in data:
        if value < 0 or (value >> frombits):
            raise ValueError("Invalid witness data value")
        acc = ((acc << frombits) | value) & max_acc
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad:
        if bits:
            ret.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        raise ValueError("Invalid witness padding")
    return ret


def _decode_segwit(addr: str) -> tuple[int, bytes]:
    if any(ord(c) < 33 or ord(c) > 126 for c in addr):
        raise ValueError("Invalid character in Bech32 address")
    if addr.lower() != addr and addr.upper() != addr:
        raise ValueError("Mixed case Bech32 address")
    lower = addr.lower()
    pos = lower.rfind("1")
    if pos < 1 or pos + 7 > len(lower) or len(lower) > 90:
        raise ValueError("Invalid Bech32 separator or length")
    hrp = lower[:pos]
    if hrp not in ("bc", "tb", "bcrt"):
        raise ValueError(f"Unsupported Bech32 HRP: {hrp}")
    data: list[int] = []
    for ch in lower[pos + 1 :]:
        if ch not in BECH32_MAP:
            raise ValueError("Invalid Bech32 data character")
        data.append(BECH32_MAP[ch])
    chk = _bech32_polymod(_bech32_hrp_expand(hrp) + data)
    if chk == BECH32_CONST:
        encoding = "bech32"
    elif chk == BECH32M_CONST:
        encoding = "bech32m"
    else:
        raise ValueError("Invalid Bech32 checksum")
    witver = data[0]
    if witver > 16:
        raise ValueError("Invalid witness version")
    if witver == 0 and encoding != "bech32":
        raise ValueError("Witness v0 must use Bech32")
    if witver != 0 and encoding != "bech32m":
        raise ValueError("Witness v1+ must use Bech32m")
    prog = bytes(_convertbits(data[1:-6], 5, 8, False))
    if len(prog) < 2 or len(prog) > 40:
        raise ValueError("Invalid witness program length")
    if witver == 0 and len(prog) not in (20, 32):
        raise ValueError("Witness v0 program must be 20 or 32 bytes")
    return witver, prog


def address_to_script_pubkey(address: str) -> bytes:
    """Decode a Bitcoin/Bitcoin Purity address (Base58 or Bech32/Bech32m) to scriptPubKey."""
    addr = address.strip()
    if not addr:
        raise ValueError("Payout address is empty")
    lower = addr.lower()
    if lower.startswith(("bc1", "tb1", "bcrt1")):
        witver, prog = _decode_segwit(addr)
        op = b"\x00" if witver == 0 else bytes((0x50 + witver,))
        return op + bytes((len(prog),)) + prog

    payload = _b58decode_check(addr)
    if len(payload) != 21:
        raise ValueError("Invalid Base58 address payload length")
    version = payload[0]
    h = payload[1:]
    if version in (0x00, 0x6F):  # P2PKH mainnet / testnet
        return b"\x76\xa9\x14" + h + b"\x88\xac"
    if version in (0x05, 0xC4):  # P2SH mainnet / testnet
        return b"\xa9\x14" + h + b"\x87"
    raise ValueError(f"Unsupported Base58 address version: {version}")


def bits_to_target(bits_hex: str) -> int:
    """Convert compact nBits hex (e.g. '1d00ffff') to a 256-bit integer target."""
    bits = int(bits_hex, 16)
    exponent = bits >> 24
    mantissa = bits & 0x007FFFFF
    if bits & 0x00800000:
        return 0
    if exponent <= 3:
        return mantissa >> (8 * (3 - exponent))
    return mantissa << (8 * (exponent - 3))


def bits_to_difficulty(bits_hex: str) -> float:
    """Convert compact nBits hex to network difficulty."""
    target = bits_to_target(bits_hex)
    if target <= 0:
        return 0.0
    return DIFF1_TARGET / target


def hash_to_difficulty(hash_int: int) -> float:
    """Convert a 256-bit little-endian header hash integer to share difficulty."""
    if hash_int <= 0:
        return float("inf")
    return DIFF1_TARGET / hash_int


def calculate_merkle_branches(txids_hex: list[str]) -> list[str]:
    """Compute Stratum V1 merkle_branch hashes (little-endian hex) for coinbase at index 0."""
    if not txids_hex:
        return []
    # In Bitcoin, internal merkle tree hashes are little-endian byte order of display txids.
    level: list[bytes | None] = [None] + [bytes.fromhex(txid)[::-1] for txid in txids_hex]
    branches: list[str] = []
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        # Partner of index 0 (coinbase) is always index 1.
        partner = level[1]
        if partner is not None:
            branches.append(partner.hex())
        next_level: list[bytes | None] = [None]
        for i in range(2, len(level), 2):
            left = level[i]
            right = level[i + 1]
            assert left is not None and right is not None
            next_level.append(double_sha256(left + right))
        level = next_level
    return branches


def compute_merkle_root(coinbase_txid_le: bytes, branches_le_hex: list[str]) -> bytes:
    """Fold coinbase txid (little-endian bytes) with Stratum merkle branches."""
    cur = coinbase_txid_le
    for branch_hex in branches_le_hex:
        cur = double_sha256(cur + bytes.fromhex(branch_hex))
    return cur
