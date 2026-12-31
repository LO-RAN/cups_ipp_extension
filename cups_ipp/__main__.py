import re
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from dynatrace_extension import Extension, Status, StatusValue

from . import mock
from .attributes import PRINTER_PROPERTIES, SERVER_PROPERTIES
from .ipp import (
    ALL,
    JOB_HELD,
    JOB_PENDING,
    JOB_PROCESSING,
    JOB_STOPPED,
    PRINTER_STOPPED,
    IppClient,
    IppError,
    as_list,
)

# Ask the server for every printer attribute; metrics below pick what they need.
PRINTER_ATTRS = [ALL]
MAX_VALUE_LEN = 200
_GEO_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?\Z")
JOB_ATTRS = ["job-state", "job-printer-uri", "time-at-creation"]
JOB_STATE_NAMES = {
    JOB_PENDING: "pending", JOB_HELD: "held",
    JOB_PROCESSING: "processing", JOB_STOPPED: "stopped",
}


def info_dimensions(attrs, prefix, allowed):
    """Flatten the allowed IPP attributes into string dimensions named <prefix><attribute>.

    Lists are comma-joined, collections / byte values / empty values are skipped and values
    are truncated. Only attributes in `allowed` are emitted, so the dimension set is stable.
    """
    dims = {}
    for name in allowed:
        vals = [v for v in as_list(attrs.get(name)) if v is not None and not isinstance(v, (dict, bytes))]
        if not vals:
            continue
        text = ",".join(str(v).lower() if isinstance(v, bool) else str(v) for v in vals)
        dims[prefix + name] = text[:MAX_VALUE_LEN]
    return dims


def printer_geo_dimensions(attrs):
    """Return latitude and longitude dimensions for a valid WGS-84 geo URI."""
    values = as_list(attrs.get("printer-geo-location"))
    if len(values) != 1 or not isinstance(values[0], str):
        return {}

    sections = values[0].strip().split(";")
    location = sections[0]
    if location[:4].lower() != "geo:":
        return {}

    coordinates = location[4:].split(",")
    if len(coordinates) not in (2, 3):
        return {}
    if any(not _GEO_NUMBER.fullmatch(value) for value in coordinates[:2]):
        return {}
    if len(coordinates) == 3 and coordinates[2] != "*" and not _GEO_NUMBER.fullmatch(coordinates[2]):
        return {}

    try:
        latitude, longitude = (Decimal(value) for value in coordinates[:2])
    except InvalidOperation:
        return {}
    if (not latitude.is_finite() or not longitude.is_finite()
            or not Decimal(-90) <= latitude <= Decimal(90)
            or not Decimal(-180) <= longitude <= Decimal(180)):
        return {}

    seen_crs = False
    for parameter in sections[1:]:
        name, separator, value = parameter.partition("=")
        if not separator or not name or not value:
            return {}
        if name.lower() == "crs":
            if seen_crs or value.lower() != "wgs84":
                return {}
            seen_crs = True

    return {
        "ipp.printer.geo.latitude": coordinates[0],
        "ipp.printer.geo.longitude": coordinates[1],
    }


def _describe_failure(e):
    """One-line description of a polling failure, with the exception type and its cause chain."""
    parts = [str(e) or type(e).__name__]
    if not isinstance(e, IppError):
        parts[0] = f"{type(e).__name__}: {parts[0]} (unexpected error, see the extension log for the traceback)"
    # IppError messages already embed their cause; only unexpected errors need the chain
    cause = None if isinstance(e, IppError) else e.__cause__
    while cause is not None and len(parts) < 4:
        text = f"{type(cause).__name__}: {cause}"
        if text not in parts[0]:
            parts.append(text)
        cause = cause.__cause__
    return " <- caused by ".join(parts)


def _join_failures(failed, limit=1000):
    """Join per-server failures for the status message, saying so when it is truncated."""
    text = "; ".join(failed)
    return text if len(text) <= limit else text[:limit - 15] + "... [truncated]"


class ExtensionImpl(Extension):
    def query(self):
        servers = self.activation_config.get("servers", []) or []
        if not servers:
            self.logger.warning("No CUPS servers configured")
            return
        failed = []
        for cfg in servers:
            host = cfg.get("host")
            if not host:
                continue
            try:
                self._poll(cfg)
            except Exception as e:  # never let one server break the others
                detail = _describe_failure(e)
                # full traceback in the extension log; unexpected (non-IPP) errors are bugs worth a stack
                self.logger.error("Polling %s failed: %s", host, detail,
                                  exc_info=not isinstance(e, IppError))
                failed.append(f"{host}: {detail}")
        if failed and len(failed) == len(servers):
            return Status(StatusValue.GENERIC_ERROR, _join_failures(failed))
        return Status(StatusValue.OK, _join_failures(failed)) if failed else None

    # ------------------------------------------------------------------
    def _poll(self, cfg):
        host = cfg["host"]
        port = cfg.get("port") or 631
        label = cfg.get("name") or host
        sdim = {"cups.server": label}
        t0 = time.monotonic()
        if cfg.get("mock_data"):
            printers, server_attrs, jobs = mock.generate(
                server=str(host), count=int(cfg.get("mock_printers") or 5), seed=label)
            server_port = port
        else:
            client = IppClient(
                host, port, tls=bool(cfg.get("tls", False)),
                verify_tls=bool(cfg.get("verify_tls", True)),
                username=cfg.get("username") or None, password=cfg.get("password") or None,
                timeout=int(cfg.get("timeout") or 10),
            )
            stage = "reading printers"
            try:
                printers = client.get_printers(PRINTER_ATTRS)
                stage = "reading server attributes"
                server_attrs = client.get_server_attributes()
                stage = "reading jobs"
                jobs = client.get_jobs(JOB_ATTRS, limit=int(cfg.get("max_jobs") or 5000))
            except Exception as e:
                self.report_metric("cups.server.up", 0, sdim)
                if isinstance(e, IppError):
                    raise IppError(f"{stage} failed: {e}") from e
                raise
            server_port = client.port
        self.report_metric("cups.server.up", 1, sdim)
        server_dims = {
            **info_dimensions(server_attrs, "ipp.server.", SERVER_PROPERTIES),
            "ipp.server.host": str(host),
            "ipp.server.port": str(server_port),
        }
        self.report_metric("cups.server.info", 1, {**sdim, **server_dims})
        self.report_metric("cups.server.response_time", (time.monotonic() - t0) * 1000, sdim)
        self.report_metric("cups.server.printers", len(printers), sdim)
        self.report_metric("cups.server.jobs.active", len(jobs), sdim)

        # Aggregate jobs per printer and state
        now = time.time()
        per_printer = {}
        for j in jobs:
            pname = urlparse(str(j.get("job-printer-uri", ""))).path.rsplit("/", 1)[-1]
            state = JOB_STATE_NAMES.get(j.get("job-state"))
            if not state:
                continue
            d = per_printer.setdefault(pname, {"counts": {}, "oldest": 0})
            d["counts"][state] = d["counts"].get(state, 0) + 1
            created = j.get("time-at-creation") or 0
            if state == "pending" and 0 < created <= now:
                d["oldest"] = max(d["oldest"], now - created)

        for p in printers:
            name = p.get("printer-name")
            if not name:
                continue
            dim = {**sdim, "cups.printer": str(name)}
            self.report_metric(
                "cups.printer.info", 1,
                {
                    **dim,
                    **info_dimensions(p, "ipp.printer.", PRINTER_PROPERTIES),
                    **printer_geo_dimensions(p),
                },
            )
            state = p.get("printer-state")
            if state is not None:
                self.report_metric("cups.printer.state", state, dim)
                self.report_metric("cups.printer.stopped", int(state == PRINTER_STOPPED), dim)
            if "printer-is-accepting-jobs" in p:
                self.report_metric("cups.printer.accepting_jobs", int(bool(p["printer-is-accepting-jobs"])), dim)
            if p.get("queued-job-count") is not None:
                self.report_metric("cups.printer.queued_jobs", p["queued-job-count"], dim)

            reasons = [r for r in as_list(p.get("printer-state-reasons")) if r != "none"]
            has_err = any(r.endswith("-error") for r in reasons)
            has_warn = any(r.endswith("-warning") for r in reasons)
            self.report_metric("cups.printer.errors", int(has_err), dim)
            self.report_metric("cups.printer.warnings", int(has_warn), dim)

            agg = per_printer.get(str(name), {"counts": {}, "oldest": 0})
            for st in JOB_STATE_NAMES.values():
                self.report_metric("cups.printer.jobs", agg["counts"].get(st, 0), {**dim, "cups.job_state": st})
            self.report_metric("cups.printer.oldest_pending_job_age", agg["oldest"], dim)

            names = as_list(p.get("marker-names"))
            levels = as_list(p.get("marker-levels"))
            for mname, lvl in zip(names, levels):
                if isinstance(lvl, int) and 0 <= lvl <= 100:  # negatives = unknown
                    self.report_metric("cups.printer.marker_level", lvl, {**dim, "cups.marker": str(mname)})


def main():
    ExtensionImpl(name="cups_ipp").run()


if __name__ == "__main__":
    main()
