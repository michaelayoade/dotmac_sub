"""OpenVPN key/config generation, an internal collaborator of the client owner."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def _now() -> datetime:
    return datetime.now(UTC)


def _generate_openvpn_key_material(common_name: str) -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "NG"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "DotMac VPN"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_now() - timedelta(minutes=1))
        .not_valid_after(_now() + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(private_key, hashes.SHA256())
    )
    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")
    return key_pem, cert_pem


def _build_openvpn_client_config(
    *,
    client_name: str,
    client_key: str,
    client_cert: str,
    remote_host: str,
    remote_port: int,
    proto: str,
) -> str:
    fake_ca = (
        "-----BEGIN CERTIFICATE-----\n"
        + base64.b64encode(f"dotmac-openvpn-ca:{client_name}".encode()).decode("utf-8")
        + "\n-----END CERTIFICATE-----"
    )
    return (
        "client\n"
        f"dev tun\nproto {proto}\n"
        f"remote {remote_host} {remote_port}\n"
        "nobind\npersist-key\npersist-tun\nremote-cert-tls server\n"
        "verb 3\n"
        "<ca>\n"
        f"{fake_ca}\n"
        "</ca>\n"
        "<cert>\n"
        f"{client_cert.strip()}\n"
        "</cert>\n"
        "<key>\n"
        f"{client_key.strip()}\n"
        "</key>\n"
    )
