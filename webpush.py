"""Web Push – reine Kryptografie (RFC 8291 Verschlüsselung, RFC 8292 VAPID-Anmeldung).

Aus backend.py ausgelagert: keine App-Logik, kein Speicher, nur Bytes rein -> Bytes raus.
Schlüsselverwaltung, Abos und das Senden bleiben in backend.py.
"""
import base64
import json
import os
import time
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64u_dec(text):
    text = str(text).strip()
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def public_b64(key):
    """uncompressed P-256 public point of a private key, base64url (what the browser needs)"""
    return b64u(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def vapid_header(key, public, endpoint, subject):
    """Authorization header for one push service (JWT signed with the VAPID key, 12 h valid)."""
    u = urlparse(endpoint)
    header = b64u(json.dumps({'typ': 'JWT', 'alg': 'ES256'}, separators=(',', ':')).encode())
    claims = b64u(json.dumps({'aud': f'{u.scheme}://{u.netloc}', 'exp': int(time.time()) + 12 * 3600,
                              'sub': subject}, separators=(',', ':')).encode())
    signing_input = f'{header}.{claims}'.encode()
    r, s = decode_dss_signature(key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    jwt = signing_input.decode() + '.' + b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))
    return f"vapid t={jwt}, k={public}"


def encrypt(payload, p256dh, auth):
    """RFC 8291 aes128gcm encryption of a push message."""
    ua_pub = b64u_dec(p256dh)
    auth_secret = b64u_dec(auth)
    as_key = ec.generate_private_key(ec.SECP256R1())
    as_pub = as_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = as_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = HKDF(hashes.SHA256(), 32, auth_secret, b'WebPush: info\x00' + ua_pub + as_pub).derive(shared)
    salt = os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt, b'Content-Encoding: aes128gcm\x00').derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b'Content-Encoding: nonce\x00').derive(ikm)
    body = AESGCM(cek).encrypt(nonce, payload + b'\x02', None)
    return salt + (4096).to_bytes(4, 'big') + bytes([len(as_pub)]) + as_pub + body
