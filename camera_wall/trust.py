"""TLS to a console whose certificate nobody has signed.

A UniFi console makes its certificate itself, so there is no authority to ask.
What helps is what SSH does: remember the certificate of the first contact, and
refuse every other one afterwards. Nothing is sent before that has been checked,
so the key of the console never reaches a stranger.

A console with a certificate of its own domain is checked the usual way instead,
because such a certificate changes every few months.
"""

import hashlib
import socket
import ssl

AUTHORITY = "authority"         # in the place of a fingerprint: the certificate is signed for this name
TIMEOUT = 8.0


class Changed(ConnectionError):
    """Somebody answers with another certificate than the one that is known."""

    def __init__(self, found):
        super().__init__("the certificate has changed")
        self.found = found


def _any():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # the fingerprint is compared instead, in connect()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def fingerprint(connection):
    return hashlib.sha256(connection.getpeercert(binary_form=True)).hexdigest()


def _open(host, port, context, timeout):
    plain = socket.create_connection((host, port), timeout)
    try:
        plain.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        plain.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        return context.wrap_socket(plain, server_hostname=host)
    except BaseException:
        plain.close()
        raise


def connect(host, port, pin, timeout=TIMEOUT):
    """An encrypted connection to the very same console as before. Raises ``Changed`` if it is another one."""
    if not pin:
        raise ValueError("a certificate has to be known first")
    if pin == AUTHORITY:
        try:
            return _open(host, port, ssl.create_default_context(), timeout)
        except ssl.SSLCertVerificationError as error:
            raise Changed(meet(host, port, timeout)) from error
    connection = _open(host, port, _any(), timeout)
    found = fingerprint(connection)
    if found != pin:
        connection.close()
        raise Changed(found)
    return connection


def meet(host, port, timeout=TIMEOUT):
    """The first contact: what to remember about the certificate."""
    try:
        _open(host, port, ssl.create_default_context(), timeout).close()
        return AUTHORITY
    except ssl.SSLCertVerificationError:
        with _open(host, port, _any(), timeout) as connection:
            return fingerprint(connection)


def readable(pin):
    """A fingerprint in the way that browsers show it."""
    return "signed by an authority" if pin == AUTHORITY else ":".join(pin[i:i + 2] for i in range(0, len(pin), 2)).upper()
