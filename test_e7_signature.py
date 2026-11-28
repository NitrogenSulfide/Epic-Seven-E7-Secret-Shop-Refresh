"""Tests for e7_signature (pure-Python Ed25519 + minisign)."""

import base64
import hashlib
import os
import tempfile
import time
import unittest

import e7_signature as es


# RFC 8032 section 7.1 test vectors.
RFC_VECTORS = [
    # (seed, public key, message, signature)
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        b"",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        bytes.fromhex("72"),
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        bytes.fromhex("af82"),
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
        "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
    (
        "833fe62409237b9d62ec77587520911e9a759cec1d19755b7da901b96dca3d42",
        "ec172b93ad5e563bf4932c70e1245034c35467ef2efd4d64ebf819683467e2bf",
        hashlib.sha512(b"abc").digest(),
        "dc2a4459e7369633a52b1bf277839a00201009a3efbf3ecb69bea2186c26b589"
        "09351fc9ac90b3ecfdfbc7c66431e0303dca179c138ac17ad9bef1177331a704",
    ),
]


def _flip(data, index, bit):
    buf = bytearray(data)
    buf[index] ^= 1 << bit
    return bytes(buf)


class Ed25519VectorTests(unittest.TestCase):
    def test_rfc8032_vectors(self):
        for i, (seed_h, pub_h, msg, sig_h) in enumerate(RFC_VECTORS, 1):
            seed = bytes.fromhex(seed_h)
            pub = bytes.fromhex(pub_h)
            sig = bytes.fromhex(sig_h)
            self.assertEqual(es.public_key(seed), pub, "TEST %d public key" % i)
            self.assertEqual(es.sign(seed, msg), sig, "TEST %d signature" % i)
            self.assertTrue(es.verify(pub, msg, sig), "TEST %d verify" % i)

    def test_message_bit_flips_fail(self):
        for i, (_, pub_h, msg, sig_h) in enumerate(RFC_VECTORS, 1):
            pub = bytes.fromhex(pub_h)
            sig = bytes.fromhex(sig_h)
            for byte in range(len(msg)):
                for bit in range(8):
                    bad = _flip(msg, byte, bit)
                    self.assertFalse(
                        es.verify(pub, bad, sig),
                        "TEST %d message bit %d:%d accepted" % (i, byte, bit),
                    )

    def test_signature_bit_flips_fail(self):
        for i, (_, pub_h, msg, sig_h) in enumerate(RFC_VECTORS, 1):
            pub = bytes.fromhex(pub_h)
            sig = bytes.fromhex(sig_h)
            for byte in range(len(sig)):
                for bit in range(8):
                    bad = _flip(sig, byte, bit)
                    self.assertFalse(
                        es.verify(pub, msg, bad),
                        "TEST %d signature bit %d:%d accepted" % (i, byte, bit),
                    )

    def test_key_bit_flips_fail(self):
        for i, (_, pub_h, msg, sig_h) in enumerate(RFC_VECTORS, 1):
            pub = bytes.fromhex(pub_h)
            sig = bytes.fromhex(sig_h)
            for byte in range(len(pub)):
                for bit in range(8):
                    bad = _flip(pub, byte, bit)
                    self.assertFalse(
                        es.verify(bad, msg, sig),
                        "TEST %d key bit %d:%d accepted" % (i, byte, bit),
                    )


class Ed25519RejectionTests(unittest.TestCase):
    def setUp(self):
        self.seed = bytes.fromhex(
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
        )
        self.pub = es.public_key(self.seed)
        self.msg = b""
        self.sig = es.sign(self.seed, self.msg)

    def test_bad_input_types(self):
        self.assertFalse(es.verify(None, self.msg, self.sig))
        self.assertFalse(es.verify("not bytes", self.msg, self.sig))
        self.assertFalse(es.verify(self.pub, None, self.sig))
        self.assertFalse(es.verify(self.pub, self.msg, None))

    def test_wrong_lengths(self):
        self.assertFalse(es.verify(b"", b"", b""))
        self.assertFalse(es.verify(self.pub[:-1], self.msg, self.sig))
        self.assertFalse(es.verify(self.pub + b"\x00", self.msg, self.sig))
        self.assertFalse(es.verify(self.pub, self.msg, self.sig[:-1]))
        self.assertFalse(es.verify(self.pub, self.msg, self.sig + b"\x00"))

    def test_s_out_of_range(self):
        r_part = self.sig[:32]
        for bad_s in (es.L, es.L + 1, 2**256 - 1, es.L + 2**200):
            bad = r_part + bad_s.to_bytes(32, "little")
            self.assertFalse(es.verify(self.pub, self.msg, bad))

    def test_y_equals_p_encoding(self):
        enc = es.P.to_bytes(32, "little")
        self.assertFalse(es.verify(enc, self.msg, self.sig))

    def test_all_zero_and_all_ff(self):
        self.assertFalse(es.verify(b"\x00" * 32, self.msg, self.sig))
        self.assertFalse(es.verify(b"\xff" * 32, self.msg, self.sig))
        self.assertFalse(es.verify(self.pub, self.msg, b"\x00" * 64))
        self.assertFalse(es.verify(self.pub, self.msg, b"\xff" * 64))


class MinisignTests(unittest.TestCase):
    def setUp(self):
        self.seed = bytes(range(32))  # 00 01 02 ... 1f
        self.key_id = bytes.fromhex("0102030405060708")
        self.pub = es.public_key(self.seed)
        self.pub_text = es.encode_public_key(self.key_id, self.pub)
        self.digest = hashlib.blake2b(b"some update zip bytes", digest_size=64).digest()
        self.trusted = "versão 0.2.9"  # non-ASCII trusted comment

    def _sig_text(self, trusted=None, untrusted=None):
        kwargs = {"seed": self.seed, "key_id": self.key_id, "digest": self.digest,
                  "trusted_comment": self.trusted if trusted is None else trusted}
        if untrusted is not None:
            kwargs["untrusted_comment"] = untrusted
        return es.make_signature(**kwargs)

    def test_encode_public_key_shape(self):
        lines = self.pub_text.split("\n")
        self.assertEqual(len(lines), 3)  # two content lines + trailing newline
        self.assertEqual(lines[0], "untrusted comment: minisign public key 0102030405060708")
        raw = base64.b64decode(lines[1], validate=True)
        self.assertEqual(raw, b"Ed" + self.key_id + self.pub)

    def test_public_key_round_trip(self):
        kid, pub = es.decode_public_key(self.pub_text)
        self.assertEqual(kid, self.key_id)
        self.assertEqual(pub, self.pub)
        # Base64-only form.
        b64_line = self.pub_text.split("\n")[1]
        kid2, pub2 = es.decode_public_key(b64_line)
        self.assertEqual(kid2, self.key_id)
        self.assertEqual(pub2, self.pub)
        # CRLF two-line form.
        kid3, pub3 = es.decode_public_key(self.pub_text.replace("\n", "\r\n"))
        self.assertEqual(kid3, self.key_id)
        self.assertEqual(pub3, self.pub)

    def test_make_signature_shape(self):
        sig = self._sig_text()
        lines = sig.split("\n")
        self.assertEqual(len(lines), 5)  # four content lines + trailing newline
        self.assertEqual(lines[0], "untrusted comment: signature from e7 release tool")
        self.assertEqual(lines[2], "trusted comment: versão 0.2.9")
        raw = base64.b64decode(lines[1], validate=True)
        self.assertEqual(len(raw), 74)
        self.assertEqual(raw[:2], b"ED")
        self.assertEqual(raw[2:10], self.key_id)
        self.assertEqual(len(base64.b64decode(lines[3], validate=True)), 64)

    def test_signature_round_trip(self):
        sig = self._sig_text()
        self.assertEqual(
            es.verify_signature(self.pub_text, self.digest, sig), self.trusted
        )

    def test_crlf_signature_accepted(self):
        sig = self._sig_text().replace("\n", "\r\n")
        self.assertEqual(
            es.verify_signature(self.pub_text, self.digest, sig), self.trusted
        )

    def test_no_trailing_newline_accepted(self):
        sig = self._sig_text().rstrip("\n")
        self.assertEqual(
            es.verify_signature(self.pub_text, self.digest, sig), self.trusted
        )

    def test_reject_comment_with_newline(self):
        with self.assertRaises(ValueError):
            es.make_signature(self.seed, self.key_id, self.digest, "a\nb")
        with self.assertRaises(ValueError):
            es.make_signature(self.seed, self.key_id, self.digest, "ok",
                              untrusted_comment="a\rb")

    def test_reject_too_long(self):
        self.assert_verify_raises("x" * 5000)

    def test_reject_wrong_line_count(self):
        sig = self._sig_text()
        self.assert_verify_raises(sig + "extra\n")  # 5 lines
        lines = sig.split("\n")
        three = "\n".join(lines[:3]) + "\n"
        self.assert_verify_raises(three)  # 3 lines

    def test_reject_missing_untrusted_prefix(self):
        sig = self._sig_text().replace("untrusted comment: ", "nope: ", 1)
        self.assert_verify_raises(sig)

    def test_reject_missing_trusted_prefix(self):
        sig = self._sig_text().replace("trusted comment: ", "nope: ", 1)
        self.assert_verify_raises(sig)

    def test_reject_bad_base64(self):
        lines = self._sig_text().split("\n")
        lines[1] = "!!! not base64 !!!"
        self.assert_verify_raises("\n".join(lines))

    def test_reject_legacy_ed_algorithm(self):
        lines = self._sig_text().split("\n")
        raw = bytearray(base64.b64decode(lines[1], validate=True))
        raw[:2] = b"Ed"  # legacy (non-prehashed) algorithm marker
        lines[1] = base64.b64encode(bytes(raw)).decode("ascii")
        self.assert_verify_raises("\n".join(lines))

    def test_reject_unknown_algorithm(self):
        lines = self._sig_text().split("\n")
        raw = bytearray(base64.b64decode(lines[1], validate=True))
        raw[:2] = b"XX"
        lines[1] = base64.b64encode(bytes(raw)).decode("ascii")
        self.assert_verify_raises("\n".join(lines))

    def test_reject_key_id_mismatch(self):
        lines = self._sig_text().split("\n")
        raw = bytearray(base64.b64decode(lines[1], validate=True))
        raw[2:10] = b"\x00" * 8
        lines[1] = base64.b64encode(bytes(raw)).decode("ascii")
        self.assert_verify_raises("\n".join(lines))

    def test_reject_bad_signature_line_length(self):
        lines = self._sig_text().split("\n")
        raw = bytearray(base64.b64decode(lines[1], validate=True))
        lines[1] = base64.b64encode(bytes(raw) + b"\x00").decode("ascii")
        self.assert_verify_raises("\n".join(lines))

    def test_reject_bad_global_signature_length(self):
        lines = self._sig_text().split("\n")
        lines[3] = base64.b64encode(b"\x00" * 63).decode("ascii")
        self.assert_verify_raises("\n".join(lines))

    def test_reject_bad_digest_length(self):
        sig = self._sig_text()
        with self.assertRaises(es.SignatureError):
            es.verify_signature(self.pub_text, self.digest[:-1], sig)
        with self.assertRaises(es.SignatureError):
            es.verify_signature(self.pub_text, "not bytes", sig)

    def test_reject_failing_file_signature(self):
        sig = self._sig_text()
        bad_digest = bytearray(self.digest)
        bad_digest[0] ^= 1
        self.assert_verify_raises(sig, digest=bytes(bad_digest))

    def test_reject_edited_trusted_comment(self):
        sig = self._sig_text()  # trusted comment is "versão 0.2.9"
        edited = sig.replace(
            "trusted comment: versão 0.2.9", "trusted comment: versão 0.2.8", 1
        )
        self.assert_verify_raises(edited)  # global signature was made for 0.2.9

    def assert_verify_raises(self, sig_text, digest=None):
        digest = self.digest if digest is None else digest
        with self.assertRaises(es.SignatureError):
            es.verify_signature(self.pub_text, digest, sig_text)


class FileDigestTests(unittest.TestCase):
    def test_file_digest_small_and_streaming(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f.bin")
            data = os.urandom(3 * (1 << 20) + 12345)
            with open(path, "wb") as fh:
                fh.write(data)
            expected = hashlib.blake2b(data, digest_size=64).digest()
            self.assertEqual(es.file_digest(path), expected)
            self.assertEqual(es.file_digest(path, chunk=4096), expected)


class SpeedTests(unittest.TestCase):
    def test_verify_speed(self):
        seed = bytes.fromhex(
            "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7"
        )
        pub = es.public_key(seed)
        msg = bytes.fromhex("af82")
        sig = es.sign(seed, msg)
        start = time.perf_counter()
        es.verify(pub, msg, sig)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 2.0, "one verify took %.3f s" % elapsed)


if __name__ == "__main__":
    unittest.main()
