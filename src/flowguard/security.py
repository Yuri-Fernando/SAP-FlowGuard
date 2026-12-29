"""Identidade e autorização.

O JWT prova QUEM é (assinatura, issuer, audience, exp, nbf). O QUE a pessoa pode fazer, e em
qual concessionária, vem do banco (``flowguard_user_roles``): revogar um papel vale na próxima
requisição, sem esperar o token expirar. Papéis dentro do token são ignorados.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import jwt

from flowguard.errors import Forbidden, Invalid, NotFound, Unauthenticated

ALGORITHMS = ["RS256", "ES256"]  # "none" e HMAC ficam de fora de propósito

PERMISSIONS: dict[str, frozenset[str]] = {
    "VIEWER": frozenset({"read"}),
    "OPERATOR": frozenset(
        {"read", "order:write", "approval:request", "writeback", "incident:write"}
    ),
    "REVIEWER": frozenset({"read", "approval:decide"}),
    "AUDITOR": frozenset({"read", "audit:read"}),
    "ADMIN": frozenset(
        {
            "read", "order:write", "approval:request", "approval:decide", "writeback",
            "incident:write", "audit:read", "integration:manage",
        }
    ),
}  # fmt: skip


@dataclass(frozen=True)
class Principal:
    subject: str
    grants: dict[str | None, frozenset[str]] = field(default_factory=dict)  # None = todas

    def can(self, permission: str, dealer_id: str | None) -> bool:
        roles = self.grants.get(None, frozenset())
        if dealer_id is not None:
            roles = roles | self.grants.get(dealer_id, frozenset())
        return any(permission in PERMISSIONS.get(role, ()) for role in roles)

    def scope(self, permission: str = "read") -> list[str] | None:
        """Concessionárias visíveis. ``None`` = todas; lista vazia é recusada antes de consultar."""
        if self.can(permission, None):
            return None
        dealers = sorted(d for d in self.grants if d is not None and self.can(permission, d))
        if not dealers:
            raise Forbidden("Your roles do not allow this operation")
        return dealers

    @property
    def visible(self) -> str:
        """Escopo de leitura no formato que o PostgreSQL recebe (ver ``tenancy``)."""
        if self.can("read", None):
            return "*"
        return ",".join(sorted(d for d in self.grants if d and self.can("read", d)))

    def narrow(self, permission: str, dealer_id: str | None) -> list[str] | None:
        """Escopo limitado ao filtro pedido. O filtro nunca amplia o que o papel permite."""
        allowed = self.scope(permission)
        if dealer_id is None:
            return allowed
        if allowed is not None and dealer_id not in allowed:
            raise NotFound("Dealer not found")
        return [dealer_id]

    def require(self, permission: str, dealer_id: str | None) -> None:
        if self.can(permission, dealer_id):
            return
        if dealer_id is not None and not self.can("read", dealer_id):
            raise NotFound("Resource not found")
        raise Forbidden("Your roles do not allow this operation")

    def tenant(self, requested: str | None) -> str:
        """Concessionária de um comando: a pedida, se permitida, ou a única que a pessoa tem."""
        if requested:
            if not self.can("read", requested):
                raise NotFound("Dealer not found")
            return requested
        own = [dealer for dealer in self.grants if dealer]
        if len(own) != 1 or None in self.grants:
            raise Invalid("dealer_id is required for users with more than one dealer")
        return own[0]


class DemoIssuer:
    """Emissor local: chave RSA só em memória, trocada a cada início do processo."""

    issuer = "urn:flowguard:demo"

    def __init__(self, audience: str) -> None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.audience = audience
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_key = self._key.public_key()

    def token(self, subject: str, ttl_seconds: int = 3600) -> str:
        now = int(time.time())
        claims = {
            "sub": subject, "iss": self.issuer, "aud": self.audience,
            "iat": now, "nbf": now, "exp": now + ttl_seconds,
        }  # fmt: skip
        return jwt.encode(claims, self._key, algorithm="RS256")


class TokenVerifier:
    def __init__(
        self,
        *,
        audience: str,
        issuer: str,
        jwks_url: str | None = None,
        demo: DemoIssuer | None = None,
    ) -> None:
        self.audience, self.demo = audience, demo
        self.issuer = demo.issuer if demo else issuer
        self._jwks = jwt.PyJWKClient(jwks_url, timeout=5) if jwks_url and not demo else None

    def subject(self, authorization: str | None) -> str:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise Unauthenticated("A bearer token is required")
        try:
            if self.demo:
                key = self.demo.public_key
            elif self._jwks:
                key = self._jwks.get_signing_key_from_jwt(token).key
            else:
                raise Unauthenticated("No identity provider is configured")
            claims = jwt.decode(
                token,
                key,
                algorithms=ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=10,
                options={"require": ["exp", "nbf", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as error:
            raise Unauthenticated("Invalid or expired token") from error
        return str(claims["sub"])
