"""webpush.py: Nachricht wie ein Browser entschlüsseln (RFC 8291) und VAPID-Signatur prüfen (RFC 8292)."""
import json
import unittest

import helpers  # noqa: F401
import backend as b
import webpush as wp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def browser_decrypt(blob, ua_key, auth):
    salt, rs, idlen = blob[:16], int.from_bytes(blob[16:20], 'big'), blob[20]
    as_pub = blob[21:21 + idlen]
    body = blob[21 + idlen:]
    ua_pub = ua_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = HKDF(hashes.SHA256(), 32, auth, b'WebPush: info\x00' + ua_pub + as_pub).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt, b'Content-Encoding: aes128gcm\x00').derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b'Content-Encoding: nonce\x00').derive(ikm)
    plain = AESGCM(cek).decrypt(nonce, body, None)
    assert rs == 4096 and plain.endswith(b'\x02')
    return plain[:-1]


class WebPushTests(unittest.TestCase):
    def test_roundtrip_like_a_browser(self):
        ua = ec.generate_private_key(ec.SECP256R1())
        auth = b'0123456789abcdef'
        msg = json.dumps({'title': 'Störung Linie 9', 'body': 'Umleitung über Hasselbachplatz 🚋'}).encode()
        blob = b._push_encrypt(msg, wp.public_b64(ua), wp.b64u(auth))
        self.assertEqual(browser_decrypt(blob, ua, auth), msg)

    def test_vapid_header_is_valid_es256(self):
        key = ec.generate_private_key(ec.SECP256R1())
        h = wp.vapid_header(key, wp.public_b64(key), 'https://fcm.googleapis.com/fcm/send/abc', 'https://mvb-app.onrender.com')
        jwt = h.split('t=')[1].split(',')[0]
        head, claims, sig = jwt.split('.')
        self.assertEqual(json.loads(wp.b64u_dec(claims))['aud'], 'https://fcm.googleapis.com')
        raw = wp.b64u_dec(sig)
        der = encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        key.public_key().verify(der, f'{head}.{claims}'.encode(), ec.ECDSA(hashes.SHA256()))   # raises if wrong
        self.assertTrue(h.endswith('k=' + wp.public_b64(key)))

    def test_backend_names_still_there(self):
        self.assertEqual(b._b64u_dec(b._b64u(b'\x00\xffhi')), b'\x00\xffhi')


if __name__ == '__main__':
    unittest.main()
