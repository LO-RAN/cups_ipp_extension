"""Mock data generator, used instead of a real IPP query when the "Mock data" switch is on.

generate() returns (printers, server_attrs, jobs) in the same shape as the IppClient
methods get_printers / get_server_attributes / get_jobs, so the regular metric code path
is exercised unchanged. Output is stable per (seed, time bucket): printers keep their
static attributes and state changes slowly, so charts look realistic rather than noisy.
"""

import random
import time

from .ipp import (
    JOB_HELD,
    JOB_PENDING,
    JOB_PROCESSING,
    JOB_STOPPED,
    PRINTER_IDLE,
    PRINTER_PROCESSING,
    PRINTER_STOPPED,
)

MAX_MOCK_PRINTERS = 50
STATE_BUCKET_SECONDS = 300  # printer state / fault changes at most every 5 minutes

_MODELS = [
    ("HP LaserJet Pro M404dn", True), ("Brother HL-L2350DW", False),
    ("Xerox VersaLink C405", True), ("Canon imageRUNNER 2630i", True),
    ("Ricoh MP C3004", True), ("Kyocera ECOSYS P2040dw", False),
]
_SITES = [
    ("Linz", "48.3069", "14.2858"), ("Vienna", "48.2082", "16.3738"),
    ("Gdansk", "54.3520", "18.6466"), ("Waltham", "42.3765", "-71.2356"),
]
_MARKERS = ["black", "cyan", "magenta", "yellow"]


def _printer_static(rng, server, index):
    model, color = rng.choice(_MODELS)
    site, lat, lon = rng.choice(_SITES)
    name = f"{site.lower()}-prn-{index + 1:02d}"
    return {
        "printer-name": name,
        "printer-info": f"{site} floor {rng.randint(1, 5)} printer",
        "printer-location": f"{site}, floor {rng.randint(1, 5)}",
        "printer-make-and-model": model,
        "printer-type": 0x900C,
        "printer-is-shared": True,
        "printer-uuid": f"urn:uuid:{rng.getrandbits(128):032x}",
        "printer-geo-location": f"geo:{lat},{lon}",
        "printer-uri-supported": [f"ipp://{server}/printers/{name}"],
        "color-supported": color,
        "pages-per-minute": rng.choice([20, 28, 35, 40]),
        "sides-supported": ["one-sided", "two-sided-long-edge"],
        "media-default": "iso_a4_210x297mm",
        "media-supported": ["iso_a4_210x297mm", "na_letter_8.5x11in"],
        "document-format-supported": ["application/pdf", "image/jpeg", "text/plain"],
        "ipp-versions-supported": ["1.1", "2.0", "2.1"],
        "_color": color,
    }


def generate(server="mock-cups", count=5, seed=None, now=None):
    """Build mock printers, server attributes and jobs for one server."""
    count = max(1, min(int(count), MAX_MOCK_PRINTERS))
    now = time.time() if now is None else now
    base = f"{seed or server}"
    bucket = int(now // STATE_BUCKET_SECONDS)

    printers, jobs = [], []
    for i in range(count):
        static_rng = random.Random(f"{base}:static:{i}")
        state_rng = random.Random(f"{base}:state:{i}:{bucket}")
        p = _printer_static(static_rng, server, i)
        color = p.pop("_color")
        name = p["printer-name"]

        roll = state_rng.random()
        if roll < 0.08:
            state, reasons = PRINTER_STOPPED, ["paused"]
        elif roll < 0.14:
            state, reasons = PRINTER_IDLE, ["media-empty-error"]
        elif roll < 0.22:
            state, reasons = PRINTER_IDLE, ["toner-low-warning"]
        elif roll < 0.5:
            state, reasons = PRINTER_PROCESSING, ["none"]
        else:
            state, reasons = PRINTER_IDLE, ["none"]

        names = _MARKERS if color else ["black"]
        # supplies drain slowly over days, with a per-printer phase
        phase = static_rng.random() * 7 * 86400
        levels = [
            max(0, 100 - int(((now + phase + k * 86400) % (14 * 86400)) / (14 * 86400) * 100))
            for k in range(len(names))
        ]

        printer_jobs = 0
        if state != PRINTER_STOPPED:
            printer_jobs = state_rng.randint(0, 6) if state == PRINTER_PROCESSING else state_rng.randint(0, 1)
        else:
            printer_jobs = state_rng.randint(2, 12)  # backlog builds up while stopped
        for _ in range(printer_jobs):
            if state == PRINTER_STOPPED:
                jstate = JOB_PENDING
            else:
                jstate = state_rng.choice([JOB_PENDING, JOB_PROCESSING, JOB_HELD, JOB_STOPPED])
            jobs.append({
                "job-state": jstate,
                "job-printer-uri": f"ipp://{server}/printers/{name}",
                "time-at-creation": int(now - state_rng.randint(5, 1800 if state == PRINTER_STOPPED else 120)),
            })

        p.update({
            "printer-state": state,
            "printer-state-reasons": reasons,
            "printer-is-accepting-jobs": state != PRINTER_STOPPED,
            "queued-job-count": printer_jobs,
            "marker-names": names,
            "marker-levels": levels,
        })
        printers.append(p)

    server_attrs = {
        "cups-version": "2.4.7",
        "ipp-versions-supported": ["1.0", "1.1", "2.0", "2.1", "2.2"],
        "charset-configured": "utf-8",
        "charset-supported": ["us-ascii", "utf-8"],
        "natural-language-configured": "en",
        "uri-security-supported": ["none", "tls"],
        "uri-authentication-supported": ["requesting-user-name", "none"],
        "document-format-supported": ["application/pdf", "text/plain"],
    }
    return printers, server_attrs, jobs
