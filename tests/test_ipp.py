"""Run: python3 -m unittest discover -s tests   (from the project root)"""
import struct
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from cups_ipp.ipp import (
    OP_CUPS_GET_PRINTERS,
    OP_GET_JOBS,
    TAG_BEG_COLLECTION,
    TAG_BOOLEAN,
    TAG_END,
    TAG_END_COLLECTION,
    TAG_ENUM,
    TAG_INTEGER,
    TAG_JOB,
    TAG_KEYWORD,
    TAG_PRINTER,
    TAG_URI,
    IppClient,
    as_list,
    build_request,
    parse_response,
)


def attr(tag, name, val):
    n = name.encode()
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(val)) + val


def i32(v):
    return struct.pack(">i", v)


def printers_response():
    b = struct.pack(">BBHI", 1, 1, 0, 1) + b"\x01"
    b += attr(0x47, "attributes-charset", b"utf-8") + b"\x04"
    b += attr(0x42, "printer-name", b"lp1")
    b += attr(TAG_ENUM, "printer-state", i32(4))
    b += attr(TAG_BOOLEAN, "printer-is-accepting-jobs", b"\x01")
    b += attr(TAG_INTEGER, "queued-job-count", i32(2))
    b += attr(TAG_KEYWORD, "printer-state-reasons", b"toner-low-warning")
    b += attr(TAG_KEYWORD, "", b"media-jam-error")
    # collection that must be skipped
    b += attr(TAG_BEG_COLLECTION, "media-col", b"")
    b += attr(0x4A, "", b"media-size") + attr(TAG_INTEGER, "", i32(1)) + attr(TAG_END_COLLECTION, "", b"")
    b += attr(0x42, "marker-names", b"Black") + attr(0x42, "", b"Cyan")
    b += attr(TAG_INTEGER, "marker-levels", i32(80)) + attr(TAG_INTEGER, "", i32(-3))
    return b + bytes([TAG_END])


def jobs_response():
    b = struct.pack(">BBHI", 1, 1, 0, 2) + b"\x01"
    b += attr(0x47, "attributes-charset", b"utf-8") + b"\x02"
    b += attr(TAG_ENUM, "job-state", i32(3))
    b += attr(TAG_URI, "job-printer-uri", b"ipp://h:631/printers/lp1")
    return b + bytes([TAG_END])


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        op = struct.unpack(">H", body[2:4])[0]
        out = printers_response() if op == OP_CUPS_GET_PRINTERS else jobs_response()
        self.send_response(200)
        self.send_header("Content-Type", "application/ipp")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


class IppTests(unittest.TestCase):
    def test_build_request_header(self):
        r = build_request(OP_GET_JOBS, "ipp://h/", ["job-state", "x"])
        self.assertEqual(r[:8], struct.pack(">BBHI", 1, 1, OP_GET_JOBS, 1))
        self.assertEqual(r[-1], TAG_END)

    def test_parse_printer(self):
        status, groups = parse_response(printers_response())
        p = [g for g in groups if g["_group"] == TAG_PRINTER][0]
        self.assertEqual(p["printer-name"], "lp1")
        self.assertEqual(p["printer-state"], 4)
        self.assertEqual(as_list(p["printer-state-reasons"]), ["toner-low-warning", "media-jam-error"])
        self.assertEqual(p["marker-levels"], [80, -3])
        self.assertNotIn("media-size", p)

    def test_parse_collection_and_special_types(self):
        b = struct.pack(">BBHI", 1, 1, 0, 1) + b"\x01" + attr(0x47, "attributes-charset", b"utf-8") + b"\x04"
        b += attr(TAG_BEG_COLLECTION, "media-col", b"")
        b += attr(0x4A, "", b"media-size") + attr(TAG_BEG_COLLECTION, "", b"")
        b += attr(0x4A, "", b"x-dimension") + attr(TAG_INTEGER, "", i32(21000))
        b += attr(TAG_END_COLLECTION, "", b"") + attr(TAG_END_COLLECTION, "", b"")
        b += attr(0x31, "printer-current-time", struct.pack(">HBBBBBBcBB", 2026, 12, 15, 9, 30, 5, 2, b"+", 1, 0))
        b += attr(0x32, "printer-resolution-default", struct.pack(">iib", 600, 600, 3))
        b += attr(0x33, "copies-supported", struct.pack(">ii", 1, 99))
        _s, groups = parse_response(b + bytes([TAG_END]))
        p = groups[1]
        self.assertEqual(p["media-col"], {"media-size": {"x-dimension": 21000}})
        self.assertEqual(p["printer-current-time"], "2026-12-15T09:30:05.2+01:00")
        self.assertEqual(p["printer-resolution-default"], "600x600dpi")
        self.assertEqual(p["copies-supported"], "1-99")

    def test_info_dimensions(self):
        from cups_ipp.__main__ import info_dimensions
        from cups_ipp.attributes import PRINTER_PROPERTIES
        d = info_dimensions({"printer-make-and-model": "Acme 1", "printer-info": ["a", "b"],
                             "printer-dns-sd-name": "lp1._ipp._tcp",
                             "printer-uri-supported": "ipp://cups/printers/lp1",
                             "printer-geo-location": "geo:37.786971,-122.399677;u=10",
                             "printer-up-time": 5, "media-col": {"x": 1}, "color-supported": True},
                            "ipp.printer.", PRINTER_PROPERTIES)
        self.assertEqual(d, {"ipp.printer.printer-make-and-model": "Acme 1",
                             "ipp.printer.printer-info": "a,b",
                             "ipp.printer.printer-dns-sd-name": "lp1._ipp._tcp",
                             "ipp.printer.printer-uri-supported": "ipp://cups/printers/lp1",
                             "ipp.printer.printer-geo-location": "geo:37.786971,-122.399677;u=10",
                             "ipp.printer.color-supported": "true"})

    def test_printer_geo_dimensions(self):
        from cups_ipp.__main__ import printer_geo_dimensions

        self.assertEqual(
            printer_geo_dimensions({"printer-geo-location": "geo:37.786971,-122.399677;u=10"}),
            {
                "ipp.printer.geo.latitude": "37.786971",
                "ipp.printer.geo.longitude": "-122.399677",
            },
        )
        self.assertEqual(
            printer_geo_dimensions({"printer-geo-location": "geo:90,180,12;crs=wgs84"}),
            {
                "ipp.printer.geo.latitude": "90",
                "ipp.printer.geo.longitude": "180",
            },
        )
        for value in (
            "https://example.test/location",
            "geo:91,0",
            "geo:0,-181",
            "geo:1e2,0",
            "geo:1,2;crs=epsg:4326",
            "geo:1,2,not-altitude",
        ):
            with self.subTest(value=value):
                self.assertEqual(printer_geo_dimensions({"printer-geo-location": value}), {})

    def test_pipeline_extracts_every_published_property(self):
        import json
        import os

        from cups_ipp.attributes import (
            PRINTER_GEO_PROPERTIES,
            PRINTER_NODE_PROPERTIES,
            SERVER_CONFIG_PROPERTIES,
            SERVER_PROPERTIES,
        )
        path = os.path.join(os.path.dirname(__file__), "..", "extension", "openpipeline", "metrics.pipeline.json")
        procs = json.load(open(path))["smartscapeNodeExtraction"]["processors"]
        printer = [p["smartscapeNode"] for p in procs
                   if p["smartscapeNode"]["nodeType"] == "EXT_CUPS_PRINTER"
                   and p["smartscapeNode"]["extractNode"]][0]
        printer_fields = {f["referencedFieldName"] for f in printer["fieldsToExtract"]}
        self.assertEqual(
            {f"ipp.printer.{x}" for x in (*PRINTER_NODE_PROPERTIES, *PRINTER_GEO_PROPERTIES)},
            {field for field in printer_fields if field.startswith("ipp.printer.")},
        )
        self.assertNotIn("ipp.printer.printer-dns-sd-name", printer_fields)
        self.assertNotIn("ipp.printer.printer-uri-supported", printer_fields)
        self.assertLessEqual(len(printer["fieldsToExtract"]), 32)
        self.assertTrue(all(f.get("strategy") in (None, "startsWith")
                            for f in printer["fieldsToExtract"]))

        server = [p["smartscapeNode"] for p in procs
                  if p["smartscapeNode"]["nodeType"] == "EXT_CUPS_SERVER"
                  and p["smartscapeNode"]["extractNode"]][0]
        server_fields = {f["referencedFieldName"] for f in server["fieldsToExtract"]}
        self.assertEqual(
            {f"ipp.server.{x}" for x in (*SERVER_PROPERTIES, *SERVER_CONFIG_PROPERTIES)},
            {field for field in server_fields if field.startswith("ipp.server.")},
        )
        self.assertLessEqual(len(server["fieldsToExtract"]), 32)
        self.assertTrue(all(f.get("strategy") in (None, "startsWith")
                            for f in server["fieldsToExtract"]))

    def test_client_against_fake_server(self):
        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = IppClient("127.0.0.1", srv.server_port)
            self.assertEqual(c.get_printers(["printer-name"])[0]["printer-name"], "lp1")
            jobs = c.get_jobs(["job-state"])
            self.assertEqual(jobs[0]["job-state"], 3)
            self.assertEqual(jobs[0]["_group"], TAG_JOB)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
