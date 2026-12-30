"""IPP attributes published as ipp.printer.* / ipp.server.* dimensions on the *.info metrics.

OpenPipeline can only copy explicitly named fields onto Smartscape nodes (prefix matching
is limited to primary_tags.). PRINTER_PROPERTIES lists the printer dimensions emitted by
__main__. PRINTER_NODE_PROPERTIES selects which of those are copied onto Smartscape nodes;
geo coordinates use two additional fields. Keep the lists aligned with
extension/openpipeline/metrics.pipeline.json (a test checks them). Limits: 32 extracted
fields per node processor, 50 dimensions per metric.
Volatile attributes (up-time, state, queued jobs, ...) are deliberately absent.
"""

PRINTER_PROPERTIES = [
    "printer-info", "printer-location", "printer-make-and-model", "printer-type",
    "printer-is-shared", "printer-uuid", "printer-dns-sd-name", "printer-geo-location",
    "printer-organization", "printer-more-info", "printer-device-id",
    "printer-uri-supported", "printer-kind", "printer-error-policy",
    "color-supported", "pages-per-minute", "pages-per-minute-color", "sides-supported",
    "print-color-mode-supported", "media-default", "media-supported",
    "printer-resolution-default", "document-format-supported",
    "ipp-versions-supported", "ipp-features-supported",
]
# Keep these in metric dimensions but make room for the derived geo coordinates on the node.
PRINTER_NODE_PROPERTIES = [
    name for name in PRINTER_PROPERTIES
    if name not in ("printer-dns-sd-name", "printer-uri-supported")
]
PRINTER_GEO_PROPERTIES = ["geo.latitude", "geo.longitude"]
# OpenPipeline allows 32 fieldsToExtract; the node uses 7 fixed fields.
assert len(PRINTER_NODE_PROPERTIES) + len(PRINTER_GEO_PROPERTIES) <= 25

SERVER_PROPERTIES = [
    "cups-version", "ipp-versions-supported", "ipp-features-supported",
    "charset-configured", "charset-supported", "natural-language-configured",
    "generated-natural-language-supported", "uri-security-supported",
    "uri-authentication-supported", "document-format-supported",
]
# Input parameters of the monitored server (not IPP attributes), also published as ipp.server.*
SERVER_CONFIG_PROPERTIES = ["host", "port"]
