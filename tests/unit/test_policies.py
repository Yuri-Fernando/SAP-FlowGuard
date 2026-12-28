"""Regras puras: sanitização, identidade, papéis, máquina de estados e configuração."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError

from flowguard import sanitize
from flowguard.config import Settings
from flowguard.dealerops.orders import TRANSITIONS, check_transition
from flowguard.errors import Forbidden, Invalid, InvalidTransition, NotFound, Unauthenticated
from flowguard.security import DemoIssuer, Principal, TokenVerifier


# --- sanitização (C13, SEC-11) --------------------------------------------------------------
@pytest.mark.parametrize(
    "secret",
    [
        "Bearer abcdef123456", "eyJhbGciOi.eyJzdWIi.c2ln", "password=hunter22", 'api_key: "k-998877"',
        "https://user:pw12345@sap.test/x", "pessoa@example.com", "123.456.789-09", "12.345.678/0001-95",
    ],
)  # fmt: skip
def test_text_masks_credentials_and_personal_data(secret):
    cleaned = sanitize.text(f"falha {secret} fim")
    assert "REDACTED" in cleaned and cleaned.startswith("falha") and cleaned.endswith("fim")
    for part in (
        "hunter22",
        "k-998877",
        "pw12345",
        "abcdef123456",
        "pessoa@",
        "123.456",
        "0001-95",
    ):
        assert part not in cleaned


def test_unknown_keys_are_hashed_and_nested_values_cleaned():
    result = sanitize.payload(
        {
            "customer_name": "Fulano",
            "status": "OPEN",
            "result": {"phone": "9", "reason": "token=abc"},
        }
    )
    assert "Fulano" not in str(result) and result["status"] == "OPEN"
    assert set(result["result"]["phone"]) == {"redacted_sha256"}
    assert "abc" not in result["result"]["reason"]


def test_canonical_hash_ignores_key_order_but_not_values():
    assert sanitize.digest({"a": 1, "b": 2}) == sanitize.digest({"b": 2, "a": 1})
    assert sanitize.digest({"a": 1}) != sanitize.digest({"a": "1"})


def test_csv_neutralizes_formulas():
    out = sanitize.to_csv(["a", "b"], [{"a": "=1+1", "b": None}, {"a": "@x", "b": "ok, sim"}])
    assert out == "a,b\r\n'=1+1,\r\n'@x,\"ok, sim\"\r\n"


# --- identidade (SEC-01, T-018) -------------------------------------------------------------
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISSUER = DemoIssuer("sap-flowguard")
VERIFIER = TokenVerifier(audience="sap-flowguard", issuer="ignored", demo=ISSUER)


def signed(key=None, algorithm="RS256", **changes):
    now = int(time.time())
    claims = {
        "sub": "ana",
        "iss": ISSUER.issuer,
        "aud": "sap-flowguard",
        "nbf": now,
        "exp": now + 60,
    }
    claims.update(changes)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key or ISSUER._key, algorithm=algorithm)


def test_valid_token_gives_the_subject():
    assert VERIFIER.subject(f"Bearer {ISSUER.token('ana')}") == "ana"


@pytest.mark.parametrize(
    "token",
    [
        signed(KEY), signed(iss="https://evil.test/"), signed(aud="other"), signed(exp=1),
        signed(nbf=int(time.time()) + 3600), signed(sub=None), signed(exp=None),
        signed("k" * 32, "HS256"), jwt.encode({"sub": "ana"}, None, algorithm="none"), "garbage", "",
    ],
)  # fmt: skip
def test_bad_tokens_are_refused(token):
    with pytest.raises(Unauthenticated):
        VERIFIER.subject(f"Bearer {token}")


def test_missing_or_wrong_scheme_and_unconfigured_provider_are_refused():
    closed = TokenVerifier(audience="sap-flowguard", issuer="https://issuer.invalid/")
    for verifier, header in (
        (VERIFIER, None),
        (VERIFIER, "Basic abc"),
        (closed, f"Bearer {signed()}"),
    ):
        with pytest.raises(Unauthenticated):
            verifier.subject(header)


# --- papéis e escopo (SEC-02, SEC-03) -------------------------------------------------------
def test_scope_is_deny_by_default_and_filters_never_widen_it():
    operator = Principal("ana", {"d1": frozenset({"OPERATOR"})})
    assert operator.scope() == ["d1"]
    assert operator.narrow("read", "d1") == ["d1"]
    with pytest.raises(NotFound):
        operator.narrow("read", "d2")
    with pytest.raises(Forbidden):
        operator.scope("audit:read")
    with pytest.raises(Forbidden):
        operator.require("approval:decide", "d1")
    with pytest.raises(NotFound):  # outro tenant: nem admite que existe
        operator.require("order:write", "d2")
    with pytest.raises(Forbidden):
        Principal("ninguém", {}).scope()


def test_global_role_sees_everything_and_must_name_the_dealer_of_a_command():
    admin = Principal("adm", {None: frozenset({"ADMIN"})})
    assert admin.scope() is None and admin.narrow("read", "d9") == ["d9"]
    assert admin.tenant("d9") == "d9"
    with pytest.raises(Invalid):
        admin.tenant(None)


def test_unknown_role_grants_nothing():
    assert not Principal("x", {None: frozenset({"ROOT"})}).can("read", None)


# --- estados (US-13) ------------------------------------------------------------------------
def test_every_transition_not_listed_is_refused():
    for current, allowed in TRANSITIONS.items():
        for target in TRANSITIONS:
            if target in allowed:
                check_transition(current, target)
            else:
                with pytest.raises(InvalidTransition):
                    check_transition(current, target)


# --- configuração ---------------------------------------------------------------------------
@pytest.mark.parametrize("shortcut", ["demo_auth", "legacy_anonymous_access"])
def test_demo_shortcuts_refuse_to_start_in_production(shortcut):
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        Settings(_env_file=None, **{shortcut: True})
    assert getattr(Settings(_env_file=None, environment="local", **{shortcut: True}), shortcut)


def test_command_dealer_is_the_only_one_or_must_be_named():
    single = Principal("ana", {"d1": frozenset({"OPERATOR"})})
    assert single.tenant(None) == single.tenant("d1") == "d1"
    with pytest.raises(NotFound):
        single.tenant("d2")
    for grants in ({"d1": frozenset({"OPERATOR"}), "d2": frozenset({"VIEWER"})},
                   {None: frozenset({"ADMIN"})}):  # fmt: skip
        with pytest.raises(Invalid):
            Principal("ana", grants).tenant(None)


def test_without_identity_provider_every_token_is_refused():
    verifier = TokenVerifier(audience="a", issuer="i", jwks_url=None, demo=None)
    with pytest.raises(Unauthenticated):
        verifier.subject("Bearer a.b.c")
