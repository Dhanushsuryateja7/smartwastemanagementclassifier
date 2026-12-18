"""
Lightweight FIDO2 / WebAuthn CBOR & cryptographic verification helpers.

Supports ES256 (ECDSA P-256) and RS256 (RSA PKCS1v15 SHA-256) authenticators
(Windows Hello, Android Fingerprint, Apple Touch ID / Face ID) using the
cryptography package without external CBOR/WebAuthn dependencies.
"""

import base64
import hashlib
import json
import struct

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64url_decode(val: str) -> bytes:
    pad = '=' * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + pad)


def _cbor_read_uint(buf: bytes, pos: int, ai: int):
    if ai < 24:
        return ai, pos
    if ai == 24:
        return buf[pos], pos + 1
    if ai == 25:
        return struct.unpack_from('>H', buf, pos)[0], pos + 2
    if ai == 26:
        return struct.unpack_from('>I', buf, pos)[0], pos + 4
    if ai == 27:
        return struct.unpack_from('>Q', buf, pos)[0], pos + 8
    raise ValueError(f"Unsupported CBOR additional info: {ai}")


def _cbor_decode(buf: bytes, pos: int = 0):
    initial = buf[pos]
    pos += 1
    major = initial >> 5
    ai = initial & 0x1F

    if major == 0:  # unsigned int
        val, pos = _cbor_read_uint(buf, pos, ai)
        return val, pos
    if major == 1:  # negative int
        val, pos = _cbor_read_uint(buf, pos, ai)
        return -1 - val, pos
    if major == 2:  # byte string
        length, pos = _cbor_read_uint(buf, pos, ai)
        return buf[pos:pos + length], pos + length
    if major == 3:  # text string
        length, pos = _cbor_read_uint(buf, pos, ai)
        return buf[pos:pos + length].decode('utf-8'), pos + length
    if major == 4:  # array
        length, pos = _cbor_read_uint(buf, pos, ai)
        arr = []
        for _ in range(length):
            item, pos = _cbor_decode(buf, pos)
            arr.append(item)
        return arr, pos
    if major == 5:  # map
        length, pos = _cbor_read_uint(buf, pos, ai)
        mp = {}
        for _ in range(length):
            k, pos = _cbor_decode(buf, pos)
            v, pos = _cbor_decode(buf, pos)
            mp[k] = v
        return mp, pos
    if major == 7:
        if ai == 20:
            return False, pos
        if ai == 21:
            return True, pos
        if ai == 22:
            return None, pos
    raise ValueError(f"Unsupported CBOR major type {major} (ai={ai})")


def cbor_loads(data: bytes):
    val, _ = _cbor_decode(data, 0)
    return val


def _cose_to_public_key_pem(cose_key: dict) -> str:
    kty = cose_key.get(1)
    if kty == 2:  # EC2
        crv = cose_key.get(-1)
        if crv != 1:
            raise ValueError(f"Unsupported EC curve: {crv}")
        x = int.from_bytes(cose_key[-2], 'big')
        y = int.from_bytes(cose_key[-3], 'big')
        pub = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    elif kty == 3:  # RSA
        n = int.from_bytes(cose_key[-1], 'big')
        e = int.from_bytes(cose_key[-2], 'big')
        pub = rsa.RSAPublicNumbers(e, n).public_key()
    else:
        raise ValueError(f"Unsupported COSE key type: {kty}")

    return pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode('ascii')


def verify_registration_response(client_data_b64: str, attestation_b64: str, expected_challenge: str, expected_rp_id: str, expected_origin: str):
    """Verify WebAuthn registration response and extract credential_id, PEM public key, and sign_count."""
    client_data_bytes = b64url_decode(client_data_b64)
    client_data = json.loads(client_data_bytes.decode('utf-8'))

    if client_data.get('type') != 'webauthn.create':
        raise ValueError("Invalid clientDataJSON type for registration.")
    if client_data.get('challenge') != expected_challenge:
        raise ValueError("Registration challenge mismatch.")
    if expected_origin and client_data.get('origin') != expected_origin:
        raise ValueError("Origin mismatch during registration.")

    att = cbor_loads(b64url_decode(attestation_b64))
    auth_data = att['authData']
    if len(auth_data) < 55:
        raise ValueError("Truncated authenticatorData.")

    rp_id_hash = auth_data[:32]
    flags = auth_data[32]
    sign_count = struct.unpack_from('>I', auth_data, 33)[0]

    if rp_id_hash != hashlib.sha256(expected_rp_id.encode('utf-8')).digest():
        raise ValueError("RP ID hash mismatch.")
    if not (flags & 0x01):  # User Present
        raise ValueError("User presence flag not set.")
    if not (flags & 0x40):  # Attested Credential Data
        raise ValueError("Missing attested credential data.")

    # Parse attestedCredentialData: 16-byte AAGUID + 2-byte credIdLen + credId + COSE key
    cred_id_len = struct.unpack_from('>H', auth_data, 53)[0]
    cred_start = 55
    cred_end = cred_start + cred_id_len
    cred_id = auth_data[cred_start:cred_end]
    cose_key = cbor_loads(auth_data[cred_end:])
    pem = _cose_to_public_key_pem(cose_key)

    return {
        'credential_id': b64url_encode(cred_id),
        'public_key_pem': pem,
        'sign_count': sign_count,
    }


def verify_assertion_response(
    client_data_b64: str,
    auth_data_b64: str,
    signature_b64: str,
    public_key_pem: str,
    prev_sign_count: int,
    expected_challenge: str,
    expected_rp_id: str,
    expected_origin: str,
) -> int:
    """Verify WebAuthn login assertion signature and return updated sign_count."""
    client_data_bytes = b64url_decode(client_data_b64)
    client_data = json.loads(client_data_bytes.decode('utf-8'))

    if client_data.get('type') != 'webauthn.get':
        raise ValueError("Invalid clientDataJSON type for authentication.")
    if client_data.get('challenge') != expected_challenge:
        raise ValueError("Authentication challenge mismatch.")
    if expected_origin and client_data.get('origin') != expected_origin:
        raise ValueError("Origin mismatch during authentication.")

    auth_data = b64url_decode(auth_data_b64)
    if len(auth_data) < 37:
        raise ValueError("Truncated authenticatorData.")

    rp_id_hash = auth_data[:32]
    flags = auth_data[32]
    sign_count = struct.unpack_from('>I', auth_data, 33)[0]

    if rp_id_hash != hashlib.sha256(expected_rp_id.encode('utf-8')).digest():
        raise ValueError("RP ID hash mismatch.")
    if not (flags & 0x01):
        raise ValueError("User presence flag not set.")

    if sign_count != 0 or prev_sign_count != 0:
        if sign_count <= prev_sign_count:
            raise ValueError("Authenticator replay counter check failed.")

    signature = b64url_decode(signature_b64)
    client_hash = hashlib.sha256(client_data_bytes).digest()
    signed_payload = auth_data + client_hash

    pub = serialization.load_pem_public_key(public_key_pem.encode('ascii'))
    if isinstance(pub, ec.EllipticCurvePublicKey):
        pub.verify(signature, signed_payload, ec.ECDSA(hashes.SHA256()))
    elif isinstance(pub, rsa.RSAPublicKey):
        pub.verify(signature, signed_payload, padding.PKCS1v15(), hashes.SHA256())
    else:
        raise ValueError("Unsupported public key algorithm.")

    return sign_count
