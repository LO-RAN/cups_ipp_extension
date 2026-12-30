"""Minimal, dependency-free IPP/1.1 client (stdlib only) for talking to CUPS.

Only the operations needed for monitoring are implemented:
CUPS-Get-Printers, Get-Printer-Attributes and Get-Jobs.
"""
import base64
import socket
import ssl
import struct
import urllib.error
import urllib.request

# Operation ids (2-byte "operation-id" field of the IPP request header; RFC 8011 / CUPS)
OP_GET_JOBS = 0x000A
OP_GET_PRINTER_ATTRIBUTES = 0x000B
OP_CUPS_GET_PRINTERS = 0x4002  # CUPS vendor extension (0x4000+ range)

# Delimiter tags (0x00-0x0F): mark the start of an attribute group, or the end of the message
TAG_OPERATION = 0x01   # operation-attributes group (charset, language, uri, filters...)
TAG_JOB = 0x02         # job-attributes group
TAG_END = 0x03         # end-of-attributes: nothing meaningful follows
TAG_PRINTER = 0x04     # printer-attributes group
TAG_UNSUPPORTED = 0x05 # unsupported-attributes group (attrs the server refused)

# Value tags (0x10+): describe the syntax of the value that follows
TAG_OCTET_STRING = 0x30
TAG_DATETIME = 0x31
TAG_RESOLUTION = 0x32
TAG_RANGE = 0x33
TAG_MEMBER_NAME = 0x4A      # memberAttrName: names the next member inside a collection
TAG_INTEGER = 0x21
TAG_BOOLEAN = 0x22
TAG_ENUM = 0x23
TAG_BEG_COLLECTION = 0x34   # start of a nested collection (like a dict)
TAG_END_COLLECTION = 0x37
TAG_KEYWORD = 0x44
TAG_URI = 0x45
TAG_CHARSET = 0x47
TAG_LANGUAGE = 0x48
TAG_NAME_WITHOUT_LANG = 0x42

# Tags whose payload is plain text and can simply be decoded as UTF-8
# (textWithLanguage, nameWithLanguage, textWithoutLanguage, nameWithoutLanguage,
#  keyword, uri, uriScheme, charset, naturalLanguage, mimeMediaType)
_TEXT_TAGS = {0x35, 0x36, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49}
ALL = "all"  # IPP requested-attributes group keyword: every attribute

# printer-state enum
PRINTER_IDLE, PRINTER_PROCESSING, PRINTER_STOPPED = 3, 4, 5
# job-state enum
JOB_PENDING, JOB_HELD, JOB_PROCESSING, JOB_STOPPED = 3, 4, 5, 6


class IppError(Exception):
    """Raised for any transport, protocol or IPP-status failure.

    Covers connection problems, HTTP errors, malformed IPP responses and IPP
    status codes >= 0x0400. Callers catch this single type to treat a CUPS
    server as unreachable or misbehaving.
    """
    pass


def _attr(tag, name, value):
    """Encode one attribute record: tag | name-length | name | value-length | value.

    Args:
        tag: IPP value tag (one byte) giving the syntax of the value.
        name: attribute name; use "" for an additional value of the previous attribute.
        value: already-encoded value bytes.

    Returns:
        The attribute record as bytes, ready to append to a request body.
    """
    n = name.encode()
    # ">BH" = big-endian (network order): 1-byte tag, 2-byte name length
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(value)) + value


def build_request(operation, uri=None, requested=(), extra=(), request_id=1):
    """Build the binary body of an IPP/1.1 request.

    Args:
        operation: operation id (e.g. OP_GET_JOBS).
        uri: optional "printer-uri" operation attribute (an ipp:// or ipps:// URI).
        requested: attribute names for "requested-attributes" (or [ALL]);
            empty means the server's default set.
        extra: iterable of (tag, name, python value) operation attributes.
        request_id: request id echoed back by the server.

    Returns:
        The complete request message as bytes (header, operation group, end tag).
    """
    # Header: version 1.1, operation id (2 bytes), request id (4 bytes)
    out = struct.pack(">BBHI", 1, 1, operation, request_id)
    out += bytes([TAG_OPERATION])
    # attributes-charset and attributes-natural-language MUST be the first two
    # operation attributes, in this order, per the IPP spec.
    out += _attr(TAG_CHARSET, "attributes-charset", b"utf-8")
    out += _attr(TAG_LANGUAGE, "attributes-natural-language", b"en")
    if uri:
        out += _attr(TAG_URI, "printer-uri", uri.encode())
    # Caller-supplied operation attributes: encode the Python value per its tag
    for tag, name, val in extra:
        if tag in (TAG_INTEGER, TAG_ENUM):
            val = struct.pack(">i", val)           # signed 32-bit big-endian
        elif tag == TAG_BOOLEAN:
            val = b"\x01" if val else b"\x00"
        else:
            val = str(val).encode()                # keyword / name / uri etc.
        out += _attr(tag, name, val)
    # Multi-valued attribute: first value carries the name, following values
    # use an empty name (IPP "additional value" encoding).
    for i, r in enumerate(requested):
        out += _attr(TAG_KEYWORD, "requested-attributes" if i == 0 else "", r.encode())
    return out + bytes([TAG_END])


def _decode(tag, raw):
    """Decode one simple (non-collection) IPP value.

    Args:
        tag: value tag of the attribute.
        raw: undecoded value bytes.

    Returns:
        int for integer/enum, bool for boolean, str for text, dateTime,
        resolution and range values, None for out-of-band tags, and the raw
        bytes for any syntax not recognised.
    """
    n = len(raw)
    if tag in (TAG_INTEGER, TAG_ENUM) and n == 4:
        return struct.unpack(">i", raw)[0]
    if tag == TAG_BOOLEAN:
        return bool(raw[0]) if raw else False
    if tag == TAG_DATETIME and n == 11:
        # RFC 2579 DateAndTime: year(2) month day hour min sec deci-sec, '+'/'-' utc-hours utc-mins
        (y,) = struct.unpack(">H", raw[:2])
        mo, d, h, mi, sec, ds = raw[2:8]
        sign, oh, om = chr(raw[8]), raw[9], raw[10]
        return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{sec:02d}.{ds}{sign}{oh:02d}:{om:02d}"
    if tag == TAG_RESOLUTION and n == 9:
        # cross-feed, feed (4 bytes each) + units byte (3 = dots/inch, 4 = dots/cm)
        x, y, u = struct.unpack(">iib", raw)
        return f"{x}x{y}{'dpi' if u == 3 else 'dpcm' if u == 4 else ''}"
    if tag == TAG_RANGE and n == 8:
        lo, hi = struct.unpack(">ii", raw)
        return f"{lo}-{hi}"
    if tag in _TEXT_TAGS or tag == TAG_OCTET_STRING:
        return raw.decode("utf-8", "replace")  # never fail on bad bytes
    if 0x10 <= tag <= 0x1F:  # out-of-band: unsupported / unknown / no-value
        return None
    return raw  # unknown syntax: hand back the raw bytes


def _read_attr(data, pos):
    """Read one attribute record at pos; return (tag, name, raw, new_pos).

    `name` is "" for an additional value of the previous attribute, `raw` is
    the undecoded value and `new_pos` is the offset of the next record.
    """
    tag = data[pos]
    (nlen,) = struct.unpack(">H", data[pos + 1:pos + 3])
    pos += 3
    name = data[pos:pos + nlen].decode("utf-8", "replace")
    pos += nlen
    (vlen,) = struct.unpack(">H", data[pos:pos + 2])
    pos += 2
    return tag, name, data[pos:pos + vlen], pos + vlen


def _read_collection(data, pos):
    """Parse collection members after a begCollection; return (dict, new_pos).

    Consumes records up to the matching endCollection. Nested collections are
    parsed recursively; a member that appears several times becomes a list.
    Raises IppError on a value with no member name or a missing end marker.
    """
    out, member = {}, None
    while pos < len(data):
        tag, name, raw, pos = _read_attr(data, pos)
        if tag == TAG_END_COLLECTION:
            return out, pos
        if tag == TAG_MEMBER_NAME:
            # Value of this record is the name of the member whose value comes next
            member = raw.decode("utf-8", "replace")
            continue
        if member is None:
            raise IppError("collection value without member name")
        if tag == TAG_BEG_COLLECTION:
            val, pos = _read_collection(data, pos)  # nested collection (recursion)
        else:
            val = _decode(tag, raw)
        # A repeated member name means a multi-valued member: promote to a list
        if member in out:
            if not isinstance(out[member], list):
                out[member] = [out[member]]
            out[member].append(val)
        else:
            out[member] = val
    raise IppError("unterminated collection")


def parse_response(data):
    """Return (status_code, [group dicts]); each group is {name: value | [values]}.

    Group dicts carry the delimiter tag under the key '_group'. Collections are
    returned as dicts, dateTime / resolution / rangeOfInteger as strings.

    Args:
        data: the raw bytes of an IPP response body.

    Raises:
        IppError: if the message is truncated or structurally invalid.
    """
    if len(data) < 9:  # 8-byte header + at least the end tag
        raise IppError("IPP response too short")
    # Header: version-major, version-minor, status-code, request-id
    _major, _minor, status, _rid = struct.unpack(">BBHI", data[:8])
    # cur = group being filled; last = name of the last attribute seen
    # (needed to attach "additional values" that have an empty name)
    pos, groups, cur, last = 8, [], None, None
    while pos < len(data):
        tag = data[pos]
        if tag == TAG_END:
            break
        if tag <= 0x05:  # delimiter tag: a single byte opens a new group
            pos += 1
            cur = {"_group": tag}
            groups.append(cur)
            last = None
            continue
        tag, name, raw, pos = _read_attr(data, pos)
        if cur is None:
            raise IppError("attribute outside of a group")
        if tag == TAG_BEG_COLLECTION:
            val, pos = _read_collection(data, pos)
        else:
            val = _decode(tag, raw)
        if name:
            last = name
            cur[name] = val
        elif last is not None:  # additional value of the previous attribute
            if not isinstance(cur[last], list):
                cur[last] = [cur[last]]
            cur[last].append(val)
    return status, groups


def as_list(v):
    """Normalize an attribute to a list (IPP returns a scalar for one value, a list for many).

    Returns [] for None (attribute absent), the list itself if already one,
    otherwise a single-element list.
    """
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


class IppClient:
    """IPP over HTTP(S) client; one instance per CUPS server.

    Wraps request building, HTTP transport (optionally TLS and Basic auth) and
    response parsing, and exposes high-level helpers for the monitored
    operations: get_printers, get_server_attributes and get_jobs.
    """

    def __init__(self, host, port=631, tls=False, verify_tls=True,
                 username=None, password=None, timeout=10):
        """Configure the client; no connection is made until the first request.

        Args:
            host: CUPS server hostname or IP.
            port: TCP port (631 is the IPP default).
            tls: use https/ipps instead of http/ipp.
            verify_tls: validate the server certificate (only used with tls).
            username: optional HTTP Basic auth user.
            password: password for `username` (empty if None).
            timeout: socket timeout in seconds for each request.
        """
        self.host, self.port, self.tls = host, int(port), tls
        self.timeout = timeout
        # HTTP URL used for the POST transport; ipp(s):// URI used inside IPP
        # messages as the target "printer-uri".
        self.base = f"{'https' if tls else 'http'}://{host}:{self.port}/"
        self.ipp_base = f"{'ipps' if tls else 'ipp'}://{host}:{self.port}/"
        self._ctx = None
        if tls:
            self._ctx = ssl.create_default_context()
            if not verify_tls:
                # Allow self-signed CUPS certificates (insecure; opt-in only)
                self._ctx.check_hostname = False
                self._ctx.verify_mode = ssl.CERT_NONE
        self._auth = None
        if username:
            # Pre-computed HTTP Basic auth header sent with every request
            tok = base64.b64encode(f"{username}:{password or ''}".encode()).decode()
            self._auth = "Basic " + tok
        self._rid = 0  # incrementing IPP request-id

    def request(self, operation, uri=None, requested=(), extra=()):
        """Send one IPP request and return the list of response attribute groups.

        Args:
            operation: operation id (e.g. OP_CUPS_GET_PRINTERS).
            uri: optional printer-uri operation attribute.
            requested: attribute names to request.
            extra: additional (tag, name, value) operation attributes.

        Returns:
            List of group dicts as produced by parse_response.

        Raises:
            IppError: on connection failure, HTTP error, bad response, or an
                IPP status code of 0x0400 or higher.
        """
        self._rid += 1
        body = build_request(operation, uri, requested, extra, self._rid)
        # IPP is carried as an HTTP POST to the server root with this content type
        req = urllib.request.Request(self.base, data=body, method="POST")
        req.add_header("Content-Type", "application/ipp")
        if self._auth:
            req.add_header("Authorization", self._auth)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as r:
                data = r.read()
        except urllib.error.HTTPError as e:   # must precede URLError (it is a subclass)
            raise IppError(f"HTTP {e.code} {e.reason}") from e
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            raise IppError(f"connection failed: {e}") from e
        status, groups = parse_response(data)
        # IPP status: 0x0000-0x00FF success, 0x0400+ client/server errors
        if status >= 0x0400:
            raise IppError(f"IPP status 0x{status:04x}")
        return groups

    # -- high level helpers -------------------------------------------------
    def get_printers(self, attrs):
        """List all printers (CUPS-Get-Printers) with the requested attributes.

        Args:
            attrs: attribute names to fetch for each printer.

        Returns:
            One attribute dict per printer.

        Raises:
            IppError: if the request fails.
        """
        groups = self.request(OP_CUPS_GET_PRINTERS, requested=attrs)
        # One printer-attributes group per printer; drop the operation group
        return [g for g in groups if g["_group"] == TAG_PRINTER]

    def get_server_attributes(self):
        """Best-effort attributes of the server root URI (CUPS-wide info). {} if refused.

        Unlike the other helpers this never raises: any IppError is swallowed
        and an empty dict returned, since not every server allows this query.
        """
        try:
            groups = self.request(OP_GET_PRINTER_ATTRIBUTES, uri=self.ipp_base, requested=[ALL])
        except IppError:
            return {}
        # Flatten the supported and "unsupported" groups into one dict,
        # skipping our internal '_group' marker.
        merged = {}
        for g in groups:
            if g["_group"] in (TAG_PRINTER, TAG_UNSUPPORTED):
                merged.update({k: v for k, v in g.items() if k != "_group"})
        return merged

    def get_jobs(self, attrs, which="not-completed", limit=0):
        """List jobs; `which` is 'not-completed' or 'completed', limit=0 means no limit.

        Args:
            attrs: job attribute names to fetch.
            which: value of the "which-jobs" filter.
            limit: maximum number of jobs to return (0 = server default/all).

        Returns:
            One attribute dict per job.

        Raises:
            IppError: if the request fails.
        """
        extra: list[tuple[int, str, str | int]] = [(TAG_KEYWORD, "which-jobs", which)]
        if limit:
            extra.append((TAG_INTEGER, "limit", limit))
        groups = self.request(OP_GET_JOBS, uri=self.ipp_base, requested=attrs, extra=extra)
        return [g for g in groups if g["_group"] == TAG_JOB]
