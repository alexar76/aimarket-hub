"""AWS Nitro attestation: a genuine document, a synthetic AWS-like chain for everything a genuine one cannot show, and
the ways an attacker or a broken client gets it wrong.

Until 2026-12-26 this check loaded the root certificate and never compared the chain with it, so with a root configured
a document signed by any self-made certificate passed (the class of CVE-2026-152000 in Veraison), and a real document
raised AttributeError.
"""
import base64
import datetime
import json
import random
import time
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import NameOID

from aimarket_hub import nitro_attestation as nitro
from aimarket_hub import tee_attestation as tee
from aimarket_hub.signing import Signer

REAL = json.loads((Path(__file__).parent / "fixtures" / "nitro-documents.json").read_text())
DOCUMENT, DEBUG = REAL["document"], REAL["debug_mode"]
PCR0 = nitro.read_pcrs(base64.b64decode(DOCUMENT["base64"]))[0]


@pytest.fixture(autouse=True)
def _no_operator_settings(monkeypatch):
    for name in ("AIMARKET_TEE_NITRO_ROOT_CERT", "AIMARKET_TEE_NITRO_ROOT_CERT_PATH", "AIMARKET_TEE_SOFTWARE_OK"):
        monkeypatch.delenv(name, raising=False)


# ── a genuine document ───────────────────────────────────────────────────────

def test_a_genuine_document_verifies_to_awss_published_root():
    ok = tee.verify_nitro_attestation(DOCUMENT["base64"], expected_pcr0=PCR0, now=DOCUMENT["at"])
    assert ok["valid"], ok
    assert ok["module_id"] == "i-020b6af9246d90e92-enc0183d09086c24190" and ok["pcrs"]["0"] == PCR0
    assert len(ok["pcrs"]) == 16 and ok["public_key"] is None and ok["nonce_checked"] is False


@pytest.mark.parametrize(("change", "reason"), [
    ({"now": None}, "not valid at this time"),
    ({"now": DOCUMENT["at"] + 600}, "old"),
    ({"now": DOCUMENT["at"] - 600}, "future|not valid"),
    ({"expected_pcr0": "22" * 48}, "PCR0 is not the expected"),
    ({"expected_pcr1": "22" * 48}, "PCR1 is not the expected"),
    ({"expected_pcr0": None}, "some enclave exists"),
    ({"expected_pcr0": "00" * 48}, "all zeros"),
    ({"expected_pcr0": "not hex"}, "not a hex digest"),
    ({"expected_nonce": b"mine"}, "nonce"),
])
def test_a_genuine_document_is_refused_for_the_wrong_question(change, reason):
    answer = tee.verify_nitro_attestation(DOCUMENT["base64"], **{"expected_pcr0": PCR0, "now": DOCUMENT["at"], **change})
    assert not answer["valid"]
    assert any(part in answer["reason"] for part in reason.split("|")), answer


def test_an_enclave_in_debug_mode_is_refused():
    answer = tee.verify_nitro_attestation(DEBUG["base64"], expected_pcr0="11" * 48, now=DEBUG["at"])
    assert not answer["valid"] and "debug mode" in answer["reason"]


def test_no_byte_of_a_genuine_document_can_change():
    raw, rnd = base64.b64decode(DOCUMENT["base64"]), random.Random(1)
    places = set(range(24)) | set(range(len(raw) - 110, len(raw))) | set(rnd.sample(range(len(raw)), 260))
    for at in sorted(places):
        changed = bytearray(raw)
        changed[at] ^= 1 << rnd.randrange(8)
        answer = tee.verify_nitro_attestation(base64.b64encode(changed).decode(), expected_pcr0=PCR0, now=DOCUMENT["at"])
        assert not answer["valid"], at
    for end in rnd.sample(range(len(raw)), 60):
        assert not tee.verify_nitro_attestation(base64.b64encode(raw[:end]).decode(), expected_pcr0=PCR0,
                                                now=DOCUMENT["at"])["valid"]


# ── a synthetic chain, shaped like AWS's ─────────────────────────────────────

def cbor(value):
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        size = 1 if n < 1 << 8 else 2 if n < 1 << 16 else 4 if n < 1 << 32 else 8
        return bytes([major << 5 | {1: 24, 2: 25, 4: 26, 8: 27}[size]]) + n.to_bytes(size, "big")
    if value is None:
        return b"\xf6"
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(map(cbor, value))
    return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())


def certificate(subject, key, issuer, issuer_key, *, ca, path=None, sign=None, days=(-1, 1)):
    now = datetime.datetime.now(datetime.timezone.utc)
    usage = dict.fromkeys(("content_commitment", "key_encipherment", "data_encipherment", "key_agreement", "crl_sign",
                           "encipher_only", "decipher_only"), False)
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
            .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)])).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now + datetime.timedelta(days=days[0]))
            .not_valid_after(now + datetime.timedelta(days=days[1]))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=path), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=not ca if sign is None else sign, key_cert_sign=ca, **usage),
                           critical=True).sign(issuer_key, hashes.SHA384()))
    return cert


def der(cert):
    return cert.public_bytes(serialization.Encoding.DER)


class Cloud:
    """An AWS of our own: root, one intermediate, and the hypervisor's certificate."""

    def __init__(self, name="test-root"):
        self.root_key, self.mid_key, self.leaf_key = (ec.generate_private_key(ec.SECP384R1()) for _ in range(3))
        self.root = certificate(name, self.root_key, name, self.root_key, ca=True)
        self.mid = certificate("zone", self.mid_key, name, self.root_key, ca=True, path=0)
        self.leaf = certificate("enclave", self.leaf_key, "zone", self.mid_key, ca=False)
        self.pem = self.root.public_bytes(serialization.Encoding.PEM).decode()

    def payload(self, **change):
        doc = {"module_id": "i-1-enc1", "digest": "SHA384", "timestamp": int(time.time() * 1000),
               "pcrs": {0: b"\x11" * 48, 1: b"\x22" * 48, 2: b"\x33" * 48}, "certificate": der(self.leaf),
               "cabundle": [der(self.root), der(self.mid)], "public_key": None, "user_data": None, "nonce": None}
        doc.update(change)
        return {k: v for k, v in doc.items() if v != "absent"}

    def document(self, key=None, protected=None, tag=False, **change):
        protected, body = cbor({1: -35}) if protected is None else protected, cbor(self.payload(**change))
        return self.sign(body, key or self.leaf_key, protected, tag)

    @staticmethod
    def sign(body, key, protected, tag=False):
        r, s = decode_dss_signature(key.sign(nitro.signature_structure(protected, body), ec.ECDSA(hashes.SHA384())))
        signature = r.to_bytes(48, "big") + s.to_bytes(48, "big")
        return base64.b64encode((b"\xd2" if tag else b"") + cbor([protected, {}, body, signature])).decode()


@pytest.fixture(scope="module")
def cloud():
    return Cloud()


@pytest.fixture
def trusted(cloud, monkeypatch):
    monkeypatch.setenv("AIMARKET_TEE_NITRO_ROOT_CERT", cloud.pem)
    return cloud


def check(document, **kw):
    return tee.verify_nitro_attestation(document, **{"expected_pcr0": "11" * 48, **kw})


def test_the_operators_own_root_replaces_awss(trusted, monkeypatch, tmp_path):
    assert check(trusted.document())["valid"] and check(trusted.document(tag=True))["valid"]
    assert check(trusted.document(nonce=b"mine"), expected_nonce=b"mine")["nonce_checked"] is True
    monkeypatch.delenv("AIMARKET_TEE_NITRO_ROOT_CERT")
    assert "trusted AWS root" in check(trusted.document())["reason"]
    # A root the operator named and we cannot read is an error, not a reason to trust another one.
    monkeypatch.setenv("AIMARKET_TEE_NITRO_ROOT_CERT_PATH", str(tmp_path / "missing.pem"))
    assert "cannot be read" in check(trusted.document())["reason"]
    (tmp_path / "root.pem").write_text(trusted.pem)
    monkeypatch.setenv("AIMARKET_TEE_NITRO_ROOT_CERT_PATH", str(tmp_path / "root.pem"))
    assert check(trusted.document())["valid"]


def test_a_document_from_another_root_is_refused(trusted):
    """The hole itself: a self-made certificate, a self-made chain, or ours with the trusted root put on top."""
    mallory = Cloud("mallory")
    assert "trusted AWS root" in check(mallory.document())["reason"]
    alone = certificate("alone", mallory.leaf_key, "alone", mallory.leaf_key, ca=False)
    assert "trusted AWS root" in check(mallory.document(certificate=der(alone), cabundle=[der(alone)]))["reason"]
    assert not check(mallory.document(cabundle=[der(trusted.root), der(mallory.mid)]))["valid"]
    same_name = Cloud("test-root")  # the name fits, the signature does not
    assert "does not verify" in check(same_name.document(cabundle=[der(trusted.root), der(same_name.mid)]))["reason"]
    assert "root" in check(trusted.document(cabundle=[der(trusted.mid)]))["reason"]


def test_who_may_issue_and_who_may_sign(trusted):
    key = ec.generate_private_key(ec.SECP384R1())

    def with_leaf(cert, signer=key, bundle=None):
        chain = [der(c) for c in bundle or [trusted.root, trusted.mid]]
        return check(trusted.document(key=signer, certificate=der(cert), cabundle=chain))

    below = certificate("below", key, "enclave", trusted.leaf_key, ca=False)
    open_mid = certificate("zone", trusted.mid_key, "test-root", trusted.root_key, ca=True)  # sets no length limit
    assert "may not issue" in with_leaf(below, bundle=[trusted.root, open_mid, trusted.leaf])["reason"]
    authority = certificate("enclave", key, "zone", trusted.mid_key, ca=True)
    assert "authority" in with_leaf(authority)["reason"]
    mute = certificate("enclave", key, "zone", trusted.mid_key, ca=False, sign=False)
    assert "may not sign" in with_leaf(mute)["reason"]
    extra = certificate("extra", key, "zone", trusted.mid_key, ca=True)  # zone allows no authority below it
    last_key = ec.generate_private_key(ec.SECP384R1())
    last = certificate("enclave", last_key, "extra", key, ca=False)
    assert "longer" in with_leaf(last, last_key, [trusted.root, trusted.mid, extra])["reason"]
    old = certificate("enclave", key, "zone", trusted.mid_key, ca=False, days=(-9, -2))
    assert "not valid at this time" in with_leaf(old)["reason"]
    small_key = ec.generate_private_key(ec.SECP256R1())
    small = certificate("enclave", small_key, "zone", trusted.mid_key, ca=False)
    assert "P-384" in check(trusted.document(certificate=der(small)))["reason"]
    assert "signature does not verify" in check(trusted.document(key=key))["reason"]


@pytest.mark.parametrize(("change", "reason"), [
    ({"timestamp": "absent"}, "timestamp"), ({"timestamp": 0}, "timestamp"), ({"timestamp": "soon"}, "timestamp"),
    ({"timestamp": 4_102_444_800_000}, "future"), ({"digest": "SHA256"}, "SHA-384"), ({"module_id": ""}, "module_id"),
    ({"pcrs": {}}, "pcrs"), ({"pcrs": {0: b"\x11"}}, "pcrs"), ({"pcrs": {40: b"\x11" * 48}}, "pcrs"),
    ({"pcrs": {"0": b"\x11" * 48}}, "pcrs"), ({"pcrs": "absent"}, "pcrs"), ({"cabundle": []}, "cabundle"),
    ({"cabundle": None}, "cabundle"), ({"cabundle": [b""]}, "malformed"), ({"cabundle": [1]}, "malformed"),
    ({"certificate": None}, "malformed"), ({"certificate": b"x"}, "malformed"), ({"nonce": 5}, "nonce"),
    ({"public_key": b""}, "public_key"), ({"public_key": b"k" * 1025}, "public_key"),
])
def test_a_signed_document_with_a_wrong_field_is_refused(trusted, change, reason):
    answer = check(trusted.document(**change))
    assert not answer["valid"] and reason in answer["reason"], answer


@pytest.mark.parametrize("raw", [
    b"", b"\x01", b"\xf6", b"\x80", b"\xa0", b"\x84\x40\xa0\x40\x40", b"\xd2" * 40 + b"\x01", b"\x9f\xff", b"\x5f\xff",
    b"\x9b" + b"\xff" * 8, b"\xbb" + b"\xff" * 8, b"\x5b" + b"\xff" * 8, b"\x81" * 5000, b"\xa2\x01\x01\x01\x02",
    b"\xa1\x40\x01", b"\x61\xff", b"\xfb" + b"\0" * 8, b"\x18", b"\x00\x00",
])
def test_malformed_input_is_an_answer_not_an_exception(raw):
    assert check(base64.b64encode(raw).decode())["valid"] is False


@pytest.mark.parametrize("text", ["", "not base64!", "A" * 200_000, None, 5, b"AAAA"])
def test_input_that_is_not_base64_text_is_an_answer(text):
    assert check(text)["valid"] is False


def test_the_header_must_say_es384_and_nothing_may_be_unprotected(trusted):
    assert "ES384" in check(trusted.document(protected=cbor({1: -7})))["reason"]
    assert "ES384" in check(trusted.document(protected=cbor({1: -35, 4: b"kid"})))["reason"]
    assert not check(trusted.document(protected=b""))["valid"]
    parts = nitro.decode_cbor(base64.b64decode(trusted.document()))
    parts[1] = {4: b"kid"}
    assert not check(base64.b64encode(cbor(parts)).decode())["valid"]


# ── the service inside the enclave, and the caller outside ───────────────────

@pytest.fixture
def service(tmp_path):
    return tee.TEEAttestationService(Signer(tmp_path / "key"))


def key_of(service):
    return base64.b64decode(service.enclave_public_key_b64)


def run_it(service, document, **kw):
    calls = []

    def run(payload):
        calls.append(payload)
        return {"echo": payload["text"]}

    args = {"expected_pcrs": {0: "11" * 48}, "run": run, **kw}
    return service.execute_with_attestation("cap@v1", "p1", {"text": "hi"}, "code-v1", 0.4, document, **args), calls


def test_a_call_in_an_attested_enclave_and_what_the_caller_can_check(trusted, service):
    out, calls = run_it(service, trusted.document(public_key=key_of(service)))
    assert out["success"] and out["security"] == "hardware" and "warning" not in out
    assert calls == [{"text": "hi"}] and out["result"] == {"echo": "hi"}
    att = tee.TEEAttestation(**out["attestation"])
    mine = {"expected_pcrs": {0: "11" * 48}}
    assert att.verify(att.code_hash, **mine) and att.verify(att.code_hash, out["enclave_public_key"], **mine)
    assert att.pcr_values == {"pcr0": "11" * 48, "pcr1": "22" * 48, "pcr2": "33" * 48}  # measured, not invented
    # The caller's own expectation decides, not the values the attestation brings along.
    assert not att.verify(att.code_hash) and not att.verify(att.code_hash, expected_pcrs={0: "44" * 48})
    assert not att.verify("other code", **mine)
    assert not att.verify(att.code_hash, base64.b64encode(b"k" * 32).decode(), **mine)
    assert not att.verify(att.code_hash, expected_nonce=b"mine", **mine)
    for change in ({"region": "moon"}, {"pcr_values": {**att.pcr_values, "pcr1": "00"}}, {"platform": "intel_tdx"},
                   {"instance_id": "i|region:moon"}, {"signature": ""}):
        assert not tee.TEEAttestation(**{**out["attestation"], **change}).verify(att.code_hash, **mine), change
    receipt = tee.TEEReceipt(out["receipt"]["receipt_id"], att, "cap@v1", "p1", out["receipt"]["input_hash"],
                             out["receipt"]["output_hash"], 0.4, 0, out["receipt"]["timestamp"])
    assert out["receipt"]["signature"].startswith("ed25519:")
    assert Signer.verify(out["enclave_public_key"], out["receipt"]["signature"][8:], receipt.canonical())


def test_der_keys_are_read_too(trusted, service):
    spki = Ed25519PrivateKey.generate().public_key()
    assert nitro.ed25519_public_key(spki.public_bytes(serialization.Encoding.DER,
                                                      serialization.PublicFormat.SubjectPublicKeyInfo)) == spki.public_bytes_raw()
    ec_der = trusted.leaf_key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert nitro.ed25519_public_key(ec_der) is None and nitro.ed25519_public_key(None) is None


def test_nothing_runs_without_a_document_that_names_this_service(trusted, service):
    for document, kw, reason in (
        ("", {}, "no Nitro attestation document"),
        (trusted.document(), {}, "signing key"),  # somebody's enclave, not this one
        (trusted.document(public_key=b"k" * 32), {}, "signing key"),
        (trusted.document(public_key=key_of(service)), {"expected_pcrs": None}, "some enclave exists"),
        (Cloud("mallory").document(public_key=key_of(service)), {}, "trusted AWS root"),
    ):
        out, calls = run_it(service, document, **kw)
        assert out == {"success": False, "error": "attestation_failed", "reason": out["reason"]} and not calls
        assert reason in out["reason"]
    with pytest.raises(TypeError, match="run"):  # it used to answer "executed" and "hardware" without running anything
        service.execute_with_attestation("cap@v1", "p1", {}, "code-v1", 0.4)


def test_platforms_without_a_verifier_are_refused(service, tmp_path):
    other = tee.TEEAttestationService(Signer(tmp_path / "key"), platform=tee.EnclavePlatform.INTEL_TDX)
    assert "no verifier" in run_it(other, "AAAA")[0]["reason"]
    with pytest.raises(RuntimeError, match="only AWS Nitro"):  # it used to invent measurements for them
        other.generate_attestation("code-v1")
    with pytest.raises(RuntimeError, match="NSM"):
        service.generate_attestation("code-v1")


def test_a_software_signature_never_passes_for_an_enclave(monkeypatch, tmp_path):
    monkeypatch.setenv("AIMARKET_TEE_SOFTWARE_OK", "1")
    service = tee.TEEAttestationService(Signer(tmp_path / "key"))
    out, calls = run_it(service, "", expected_pcrs=None)
    assert calls and out["security"] == "software" and "SIMULATED" in out["warning"]
    assert "gdpr" not in json.dumps(out).lower() and "hipaa" not in json.dumps(out).lower()
    att = tee.TEEAttestation(**out["attestation"])
    assert att.verify(att.code_hash, out["enclave_public_key"])
    monkeypatch.delenv("AIMARKET_TEE_SOFTWARE_OK")
    assert not att.verify(att.code_hash, out["enclave_public_key"])
    monkeypatch.setenv("AIMARKET_TEE_SOFTWARE_OK", "1")
    monkeypatch.setattr(tee, "_tee_production_mode", lambda: True)
    assert not att.verify(att.code_hash, out["enclave_public_key"])
    assert tee.TEEAttestationService(Signer(tmp_path / "key")).security == "hardware"


# ── the vector the three SDKs test against ───────────────────────────────────

VECTOR = Path(__file__).parents[2] / "aimarket-sdks" / "test-vectors" / "tee-receipt.json"


def sdk_vector():
    """An attestation and a receipt signed by this hub's code, and the changes a client must refuse. The key is made
    from a public seed: it is nobody's enclave."""
    key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))

    def signed(thing):
        thing.signature = tee.SIGNATURE_PREFIX + base64.b64encode(key.sign(thing.canonical().encode())).decode()
        return thing

    given, answered = {"text": "Grüße, ünïcode", "n": 21.0}, {"words": 2, "score": 0.5}
    att = signed(tee.TEEAttestation(
        platform="aws_nitro", enclave_id="enclave_0f1e2d3c4b5a6978", code_hash="c0" * 32,
        pcr_values={"pcr0": "a0" * 48, "pcr1": "a1" * 48, "pcr2": "a2" * 48}, instance_id="i-0123456789abcdef0",
        region="us-east-1", timestamp="2099-01-01T00:00:00Z", ttl_s=300))
    receipt = signed(tee.TEEReceipt(
        "tee_rcpt_1", att, "words.count@v1", "prod-1", tee.value_digest(given), tee.value_digest(answered), 0.4, 12,
        "2099-01-01T00:00:01Z"))
    shown = {k: getattr(att, k) for k in ("platform", "enclave_id", "code_hash", "pcr_values", "instance_id", "region",
                                          "timestamp", "ttl_s", "signature")}
    # What an attacker would want: the same signed text, cut into other fields.
    moved = {"instance_id": "i-0123456789abcdef0|region:us-east-1", "region": ""}
    text = att.canonical().replace("|region:us-east-1|", "|region:us-east-1|region:|")
    moved["signature"] = tee.SIGNATURE_PREFIX + base64.b64encode(key.sign(text.encode())).decode()
    return {
        "about": "Written by aimarket-hub/tests/test_nitro_attestation.py (run it as a script). A client that trusts "
                 "enclavePublicKeyHex for aws_nitro and codeHash for capabilityId accepts attestation and receipt, and "
                 "refuses each case of `refused`: the fields named there replace the ones above.",
        "enclavePublicKeyHex": key.public_key().public_bytes_raw().hex(),
        "capabilityId": "words.count@v1",
        "codeHash": att.code_hash,
        "input": jcs_text(given),
        "output": jcs_text(answered),
        "attestation": shown,
        "attestationCanonical": att.canonical(),
        "receipt": receipt.to_dict(),
        "receiptCanonical": receipt.canonical(),
        "refused": [
            {"name": "another input", "input": '{"n":22,"text":"Grüße, ünïcode"}'},
            {"name": "another output", "output": '{"score":0.6,"words":2}'},
            {"name": "receipt without a signature", "receipt": {"signature": ""}},
            {"name": "receipt signed by nobody", "receipt": {"signature": "ed25519:" + base64.b64encode(bytes(64)).decode()}},
            {"name": "receipt with the attestation's signature", "receipt": {"signature": att.signature}},
            {"name": "receipt with a changed price", "receipt": {"price_micro_usd": 400001}},
            {"name": "receipt with a changed time", "receipt": {"timestamp": "2099-01-01T00:00:02Z"}},
            {"name": "receipt of another capability", "receipt": {"capability_id": "words.count@v2"}},
            {"name": "receipt of another enclave", "receipt": {"attestation_id": "enclave_ffffffffffffffff"}},
            {"name": "attestation of other code", "attestation": {"code_hash": "c1" * 32}},
            {"name": "attestation with a changed PCR1", "attestation": {"pcr_values": {**att.pcr_values, "pcr1": "00" * 48}}},
            {"name": "attestation without measurements", "attestation": {"pcr_values": {}}},
            {"name": "attestation for a platform without a key", "attestation": {"platform": "intel_tdx"}},
            {"name": "attestation without a signature", "attestation": {"signature": ""}},
            {"name": "attestation with a field that holds another field", "attestation": moved},
        ],
    }


def jcs_text(value):
    from aimarket_hub import rfc8785
    return rfc8785.canonicalize(value).decode()


@pytest.mark.skipif(not VECTOR.parent.is_dir(), reason="the SDKs live beside the hub in the monorepo only")
def test_the_sdks_test_against_what_this_hub_signs():
    assert json.loads(VECTOR.read_text(encoding="utf-8")) == sdk_vector()


if __name__ == "__main__":
    VECTOR.write_text(json.dumps(sdk_vector(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
