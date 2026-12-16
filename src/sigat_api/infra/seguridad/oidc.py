"""Proveedor de identidad institucional (RI-008 / Arquitectura §6.1).

La organización no debe administrar aquí las credenciales de sus empleados: cuando
``usuario.usua_proveedor = 'externo'`` la autenticación se delega a un emisor
OIDC (``SIGAT_OIDC_EMISOR``) y ``usua_sujeto_externo`` guarda el ``sub``.
"""

import asyncio
import json
import urllib.parse
import urllib.request
from typing import Any

import jwt

from sigat_api.compartido.errores import ReglaNegocio
from sigat_api.config import obtener_configuracion


def _http_json(url: str, *, data: dict[str, str] | None = None) -> dict[str, Any]:
    cuerpo = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    request = urllib.request.Request(  # noqa: S310 - URL fija del emisor configurado
        url,
        data=cuerpo,
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
        return dict(json.loads(response.read().decode("utf-8")))


async def intercambiar_codigo(codigo: str, verificador_pkce: str, redireccion: str) -> dict[str, str]:
    """Intercambia el código de autorización por los tokens del proveedor y devuelve sus reclamos."""
    cfg = obtener_configuracion()
    if not cfg.oidc_emisor or not cfg.oidc_cliente_id:
        raise ReglaNegocio(
            "El proveedor institucional no está configurado (SIGAT_OIDC_EMISOR / SIGAT_OIDC_CLIENTE_ID).",
            codigo="OIDC_NO_CONFIGURADO",
        )
    emisor = cfg.oidc_emisor.rstrip("/")
    descubrimiento = await asyncio.to_thread(_http_json, f"{emisor}/.well-known/openid-configuration")
    token_endpoint = str(descubrimiento["token_endpoint"])
    datos = {
        "grant_type": "authorization_code",
        "code": codigo,
        "redirect_uri": redireccion,
        "client_id": cfg.oidc_cliente_id,
        "code_verifier": verificador_pkce,
    }
    if cfg.oidc_cliente_secreto is not None:
        datos["client_secret"] = cfg.oidc_cliente_secreto.get_secret_value()

    def _intercambiar() -> dict[str, Any]:
        return _http_json(token_endpoint, data=datos)

    tokens = await asyncio.to_thread(_intercambiar)
    id_token = tokens.get("id_token")
    if not id_token:
        return {str(k): str(v) for k, v in tokens.items()}
    jwks_uri = str(descubrimiento.get("jwks_uri") or "")
    if not jwks_uri:
        raise ReglaNegocio("El emisor OIDC no publica jwks_uri.", codigo="OIDC_INVALIDO")

    def _verificar() -> dict[str, Any]:
        jwk_client = jwt.PyJWKClient(jwks_uri)
        clave = jwk_client.get_signing_key_from_jwt(str(id_token)).key
        return dict(
            jwt.decode(
                str(id_token),
                clave,
                algorithms=["RS256", "ES256"],
                audience=cfg.oidc_cliente_id,
                issuer=emisor,
            )
        )

    reclamos = await asyncio.to_thread(_verificar)
    reclamos["access_token"] = str(tokens.get("access_token", ""))
    return {str(k): str(v) for k, v in reclamos.items()}
