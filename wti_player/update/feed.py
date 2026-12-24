"""Fetch and read a ``wti.appcast/1`` feed. The only module here that
touches the network, together with :mod:`download`.

Every failure is a :class:`FeedProblem` with one sentence for the person.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlparse

from . import keys as trust
from .minisig import PublicKey, verify_any

SCHEMA = "wti.appcast/1"
PLATFORM = "windows-x86_64"
FEED_CAP = 256 * 1024
#: The most the Player will fetch for an installer, whatever the feed says.
INSTALLER_CAP = 512 * 1024 * 1024
TIMEOUT_SECONDS = 15.0
USER_AGENT = "WeTheIndiesPlayer-update-check/1"

Fetch = Callable[[str, int], bytes]


class FeedProblem(Exception):
    """The feed could not be trusted or read. ``str(problem)`` is the sentence.

    ``missing`` is True when the server answered that the file is not there
    (HTTP 404): the internet worked, and only :func:`fetch_release` knows
    whether that means "nothing published yet" (the feed itself) or a
    publishing slip (a signature or an installer that should be there).
    """

    def __init__(self, sentence: str, *, missing: bool = False) -> None:
        super().__init__(sentence)
        self.missing = missing


#: What Help > Check for a new Player says when no feed is published yet (GW-9).
NOTHING_PUBLISHED = "No newer Goldwing has been published yet. The Goldwing you have is unchanged."


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    sha256: str
    size: int
    signature: str
    installer: str
    args: tuple[str, ...]
    notes_url: str = ""
    notes: str = ""
    min_upgradable_from: str = ""
    endpoint: str = ""


@dataclass
class FetchLog:
    """What a check tried, for the log line. Never sent anywhere."""

    tried: list[str] = field(default_factory=list)


def host_allowed(url: str, allowed: frozenset[str] = trust.ALLOWED_HOSTS) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "") in allowed


class Stopped(FeedProblem):
    """The person stopped the download. Not a failure: nothing is said about it."""


#: How much is read at a time. Small enough that Cancel answers at once and
#: the count moves; large enough that the loop costs nothing.
CHUNK_BYTES = 256 * 1024

Progress = Callable[[int, int], None]


#: The certificates a Mac keeps for programs that do not use its own library.
MAC_CERTIFICATES = "/etc/ssl/cert.pem"


#: Where the distributions keep theirs. A packed Python looks where the one
#: that built it did, and most of the others have no such file.
LINUX_CERTIFICATES = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Mint, Arch
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, Red Hat
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, Red Hat, older ones
    "/etc/ssl/ca-bundle.pem",  # openSUSE
    "/var/lib/ca-certificates/ca-bundle.pem",  # openSUSE
    "/etc/ssl/cert.pem",  # Alpine, and others
)


def _linux_trust() -> dict[str, ssl.SSLContext]:
    """The distribution's own certificates. None found is Python's own answer, which still checks."""
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return {}  # somebody has said where theirs are, and Python listens to that
    for place in LINUX_CERTIFICATES:
        try:
            context = ssl.create_default_context(cafile=place)
        except (OSError, ssl.SSLError):
            continue
        if context.cert_store_stats()["x509_ca"]:
            return {"context": context}
    return {}


def _trust() -> dict[str, ssl.SSLContext]:
    """macOS: the certificates to check a server against, for a Python with none.

    The Python a Mac build is made from has no list of its own, so every https
    address fails and the person is told to check their internet. The Mac's own
    list is used instead. Checking is never turned off.
    """
    if sys.platform == "linux":
        return _linux_trust()
    if sys.platform != "darwin" or ssl.get_default_verify_paths().cafile is not None:
        return {}
    return {"context": ssl.create_default_context(cafile=MAC_CERTIFICATES)}


def fetch_bytes(
    url: str,
    cap: int,
    timeout: float = TIMEOUT_SECONDS,
    *,
    progress: Progress | None = None,
    stop: Callable[[], bool] | None = None,
) -> bytes:
    """GET ``url`` over https, no cookies, no identifiers, at most ``cap`` bytes.

    Raises :class:`FeedProblem` for anything that is not a complete, in-cap
    body from an allowed host (redirects included).

    ``progress(done, total)`` is told how far the read is, ``total`` being the
    length the server named or 0 when it named none. ``stop()`` is asked
    between pieces; when it says yes the read ends with :class:`Stopped`.
    """
    if not host_allowed(url):
        raise FeedProblem("That address is not one Goldwing fetches from.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout, **_trust()) as response:
            if not host_allowed(response.geturl()):
                raise FeedProblem("The download was sent somewhere Goldwing does not fetch from.")
            total = _named_length(response)
            pieces: list[bytes] = []
            done = 0
            # One byte past the cap is read, so "too much" can be told from "exactly the cap".
            while done <= cap:
                if stop is not None and stop():
                    raise Stopped("The download was stopped.")
                piece = response.read(min(CHUNK_BYTES, cap + 1 - done))
                if not piece:
                    break
                pieces.append(piece)
                done += len(piece)
                if progress is not None:
                    progress(done, total)
            data = b"".join(pieces)
    except FeedProblem:
        raise
    except urllib.error.HTTPError as error:
        # The server answered, so the internet is fine (GW-9, 15 Sep 2026), and
        # "check your internet" would blame the person for our missing file.
        # The sentence stays neutral here: an installer or a signature that 404s
        # after a feed named it is a publishing slip, not "you are up to date".
        if error.code == 404:
            raise FeedProblem(
                "The release server does not have that file. Try again later.", missing=True
            ) from error
        raise FeedProblem(
            "The release server did not answer properly. Try again later."
        ) from error
    except Exception as error:
        raise FeedProblem(
            "Could not reach We the Indies. Check your internet, then try again."
        ) from error
    if len(data) > cap:
        raise FeedProblem("The release server sent more than Goldwing will read.")
    return bytes(data)


def _named_length(response: object) -> int:
    """The Content-Length the server named, or 0 when it named none or nonsense."""
    try:
        return max(0, int(response.headers.get("Content-Length") or 0))  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return 0


def parse_feed(
    raw: bytes,
    sig_text: str,
    pubs: list[PublicKey],
    *,
    app: str = trust.APP,
    channel: str = trust.CHANNEL,
) -> Release:
    """A verified :class:`Release`, or :class:`FeedProblem`. Signature first,
    then shape: nothing unsigned is even parsed."""
    if not pubs:
        raise FeedProblem("This build carries no release key, so it cannot check.")
    if not verify_any(raw, sig_text, pubs):
        raise FeedProblem("The release feed is not signed by We the Indies.")
    try:
        feed = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise FeedProblem("The release feed could not be read.") from error
    if not isinstance(feed, dict) or feed.get("schema") != SCHEMA:
        raise FeedProblem("The release feed is in a shape Goldwing does not read.")
    if feed.get("app") != app or feed.get("channel") != channel:
        raise FeedProblem("The release feed is for a different program.")
    version = str(feed.get("version", ""))
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise FeedProblem("The release feed names a version Goldwing does not read.")
    block = (feed.get("platforms") or {}).get(PLATFORM)
    if not isinstance(block, dict):
        raise FeedProblem("The release feed has nothing for this computer.")
    url = str(block.get("url", ""))
    if not host_allowed(url):
        raise FeedProblem("The release feed points somewhere Goldwing does not fetch from.")
    sha256 = str(block.get("sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise FeedProblem("The release feed has no usable checksum.")
    size = block.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise FeedProblem("The release feed has no usable size.")
    if size > INSTALLER_CAP:
        raise FeedProblem("The release feed names a download larger than Goldwing will fetch.")
    signature = block.get("signature")
    if not isinstance(signature, str) or not signature.strip():
        raise FeedProblem("The release feed carries no signature for the installer.")
    args = block.get("args") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise FeedProblem("The release feed's install arguments could not be read.")
    return Release(
        version=version,
        url=url,
        sha256=sha256,
        size=size,
        signature=signature,
        installer=str(block.get("installer", "")),
        args=tuple(args),
        # The one URL handed to the browser: only from a host we fetch from.
        notes_url=(str(feed.get("notes_url", "")) if host_allowed(str(feed.get("notes_url", ""))) else ""),
        notes=str(feed.get("notes", "")),
        min_upgradable_from=str(feed.get("min_upgradable_from", "")),
    )


def fetch_release(
    endpoints: tuple[str, ...],
    pubs: list[PublicKey],
    *,
    fetch: Fetch = fetch_bytes,
    log: FetchLog | None = None,
) -> Release:
    """The first endpoint that yields a verified feed wins. A signed feed
    that fails verification at one endpoint does not fall through to the
    next: a bad signature is an answer, not an outage."""
    if not pubs:
        raise FeedProblem("This build carries no release key, so it cannot check.")
    last: FeedProblem | None = None
    # Any endpoint that answered "no feed here" means nothing is published yet,
    # whatever a later endpoint says: a second host that is unreachable or not
    # set up must not turn that into "check your internet" (TG-2, 15 Sep 2026).
    feed_missing = False
    for endpoint in endpoints:
        if log is not None:
            log.tried.append(endpoint)
        try:
            raw = fetch(endpoint, FEED_CAP)
        except FeedProblem as problem:
            feed_missing = feed_missing or problem.missing
            last = problem
            continue
        try:
            sig_text = fetch(endpoint + ".minisig", FEED_CAP).decode("utf-8", errors="replace")
        except FeedProblem as problem:
            # A feed with no signature beside it is a publishing slip, never
            # "nothing published": its own sentence stands.
            last = problem
            continue
        release = parse_feed(raw, sig_text, pubs)
        return Release(**{**release.__dict__, "endpoint": endpoint})
    if feed_missing:
        raise FeedProblem(NOTHING_PUBLISHED, missing=True) from last
    raise last or FeedProblem(
        "Could not reach We the Indies. Check your internet, then try again."
    )
