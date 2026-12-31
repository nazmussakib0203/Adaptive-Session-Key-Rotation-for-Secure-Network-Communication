"""Real X25519 and X25519MLKEM768 key exchange through OpenSSL's own library.

This lets the two virtual machines measure what the simulator only models. It calls libcrypto directly with
ctypes, so timings contain no process start-up. Needs OpenSSL 3.5 or newer; set LIBCRYPTO to the path of
libcrypto.so.3 when the system library is older.
SOURCE: OpenSSL 3.5 manual pages EVP_PKEY_encapsulate, EVP_PKEY_decapsulate, EVP_KEM-X25519, EVP_KEM-ML-KEM.
The exchange is not authenticated: it is a measurement tool for an isolated lab, not a secure protocol.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os

GROUPS = {"classical": "X25519", "hybrid": "X25519MLKEM768"}
SHARE_BYTES = {"classical": (32, 32), "hybrid": (1216, 1120)}  # SOURCE: RFC 7748 and the ML-KEM TLS draft


def _load() -> ctypes.CDLL:
    """Open libcrypto, check its version and declare the pointer types that are used."""
    name = os.environ.get("LIBCRYPTO") or ctypes.util.find_library("crypto")
    if name is None:
        raise RuntimeError("libcrypto not found; set LIBCRYPTO")
    library = ctypes.CDLL(name)
    library.OpenSSL_version_num.restype = ctypes.c_ulong
    if library.OpenSSL_version_num() < 0x30500000:
        raise RuntimeError("OpenSSL 3.5 or newer is needed; build it with testbed/build_openssl.sh "
                           "and set LIBCRYPTO")
    pointer, size, text = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p
    signatures = {
        "EVP_PKEY_Q_keygen": (pointer, [pointer, text, text]),
        "EVP_PKEY_CTX_new_from_pkey": (pointer, [pointer, pointer, text]),
        "EVP_PKEY_new_raw_public_key_ex": (pointer, [pointer, text, text, text, size]),
        "EVP_PKEY_get1_encoded_public_key": (size, [pointer, ctypes.POINTER(pointer)]),
        "EVP_PKEY_encapsulate_init": (ctypes.c_int, [pointer, pointer]),
        "EVP_PKEY_decapsulate_init": (ctypes.c_int, [pointer, pointer]),
        "EVP_PKEY_CTX_set_kem_op": (ctypes.c_int, [pointer, text]),
        "EVP_PKEY_encapsulate": (ctypes.c_int, [pointer, text, ctypes.POINTER(size), text,
                                                ctypes.POINTER(size)]),
        "EVP_PKEY_decapsulate": (ctypes.c_int, [pointer, text, ctypes.POINTER(size), text, size]),
        "EVP_PKEY_free": (None, [pointer]),
        "EVP_PKEY_CTX_free": (None, [pointer]),
        "CRYPTO_free": (None, [pointer, text, ctypes.c_int]),
    }
    for function, (result, arguments) in signatures.items():
        getattr(library, function).restype = result
        getattr(library, function).argtypes = arguments
    return library


class PrivateShare:
    """The client's temporary key pair for one rotation."""

    def __init__(self, library: ctypes.CDLL, regime: str) -> None:
        """Generate the pair and keep the public half as bytes."""
        self.library, self.regime = library, regime
        self.handle = library.EVP_PKEY_Q_keygen(None, None, GROUPS[regime].encode())
        if not self.handle:
            raise RuntimeError(f"{GROUPS[regime]} is not supported by this OpenSSL")
        buffer = ctypes.c_void_p()
        length = library.EVP_PKEY_get1_encoded_public_key(self.handle, ctypes.byref(buffer))
        self.public = ctypes.string_at(buffer, length)
        library.CRYPTO_free(buffer, b"", 0)

    def __del__(self) -> None:
        """Release the key pair."""
        if getattr(self, "handle", None):
            self.library.EVP_PKEY_free(self.handle)
            self.handle = None


class KeyExchange:
    """The three operations of one rotation: generate (client), respond (gateway), finish (client)."""

    def __init__(self, regime: str) -> None:
        """Choose the regime and load the library."""
        if regime not in GROUPS:
            raise ValueError(f"unknown regime {regime!r}")
        self.regime, self.library = regime, _load()

    def generate(self) -> PrivateShare:
        """Create the client's key pair."""
        return PrivateShare(self.library, self.regime)

    def _context(self, handle: int, start: str) -> int:
        """Open a KEM operation on a key; plain X25519 must be told to use DHKEM (RFC 9180)."""
        context = self.library.EVP_PKEY_CTX_new_from_pkey(None, handle, None)
        if not context or getattr(self.library, start)(context, None) <= 0:
            raise RuntimeError(f"{start} failed")
        if self.regime == "classical" and self.library.EVP_PKEY_CTX_set_kem_op(context, b"DHKEM") <= 0:
            raise RuntimeError("DHKEM is not available")
        return int(context)

    def respond(self, public: bytes) -> tuple[bytes, bytes]:
        """Return (reply for the client, shared secret), using the client's public share."""
        library = self.library
        handle = library.EVP_PKEY_new_raw_public_key_ex(None, GROUPS[self.regime].encode(), None, public,
                                                        len(public))
        if not handle:
            raise ValueError("invalid public share")
        context = self._context(handle, "EVP_PKEY_encapsulate_init")
        try:
            reply, secret = ctypes.create_string_buffer(2048), ctypes.create_string_buffer(128)
            reply_size, secret_size = ctypes.c_size_t(2048), ctypes.c_size_t(128)
            if library.EVP_PKEY_encapsulate(context, reply, ctypes.byref(reply_size), secret,
                                            ctypes.byref(secret_size)) <= 0:
                raise RuntimeError("encapsulation failed")
            return reply.raw[: reply_size.value], secret.raw[: secret_size.value]
        finally:
            library.EVP_PKEY_CTX_free(context)
            library.EVP_PKEY_free(handle)

    def finish(self, share: PrivateShare, reply: bytes) -> bytes:
        """Return the shared secret from the gateway's reply."""
        context = self._context(share.handle, "EVP_PKEY_decapsulate_init")
        try:
            secret, size = ctypes.create_string_buffer(128), ctypes.c_size_t(128)
            if self.library.EVP_PKEY_decapsulate(context, secret, ctypes.byref(size), reply,
                                                 len(reply)) <= 0:
                raise RuntimeError("decapsulation failed")
            return secret.raw[: size.value]
        finally:
            self.library.EVP_PKEY_CTX_free(context)
