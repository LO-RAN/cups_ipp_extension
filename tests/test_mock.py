import unittest

from cups_ipp import mock
from cups_ipp.__main__ import info_dimensions, printer_geo_dimensions
from cups_ipp.attributes import PRINTER_PROPERTIES


class MockTest(unittest.TestCase):
    def test_shape_and_determinism(self):
        a = mock.generate("h", count=4, now=1_000_000)
        b = mock.generate("h", count=4, now=1_000_000)
        self.assertEqual(a, b)
        printers, server, jobs = a
        self.assertEqual(len(printers), 4)
        self.assertEqual(len({p["printer-name"] for p in printers}), 4)
        self.assertIn("cups-version", server)
        for p in printers:
            self.assertEqual(len(p["marker-names"]), len(p["marker-levels"]))
            self.assertTrue(info_dimensions(p, "ipp.printer.", PRINTER_PROPERTIES))
            self.assertTrue(printer_geo_dimensions(p))
        names = {p["printer-name"] for p in printers}
        for j in jobs:
            self.assertIn(j["job-printer-uri"].rsplit("/", 1)[-1], names)

    def test_count_clamped(self):
        self.assertEqual(len(mock.generate(count=999)[0]), mock.MAX_MOCK_PRINTERS)
        self.assertEqual(len(mock.generate(count=0)[0]), 1)


if __name__ == "__main__":
    unittest.main()
