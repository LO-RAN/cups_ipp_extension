# CUPS IPP extension for Dynatrace (`custom:cups-ipp`, v0.0.35)

## Purpose
The extension monitors **CUPS print servers** (for example on Solaris) by querying them over **IPP**. It is written in Python (≥ 3.10) with the Dynatrace Extensions 2.0 SDK. It runs in **local** (OneAgent) or **remote** (ActiveGate) mode and requires Dynatrace 1.348.0 or later.

## How it works
- **Custom IPP client** ([ipp.py](cups_ipp/ipp.py)): an IPP/1.1 client built on the standard library, with no external dependency. It implements three operations: `CUPS-Get-Printers`, `Get-Printer-Attributes` and `Get-Jobs`. It decodes collections, dates, resolutions and ranges. It supports HTTP or HTTPS, optional TLS verification and Basic authentication.
- **Collection cycle** ([\_\_main\_\_.py](cups_ipp/__main__.py)): on each cycle the extension walks through the configured servers. For each one it reads the printer list (all attributes), the server-level attributes and the jobs that are not completed. It then groups jobs by printer and by state.
- **Robustness**: a failing server does not stop the others from being polled. If all of them fail, the extension reports an error status (`GENERIC_ERROR`). If only some fail, the status is `OK` with a message listing the failures.

## Configuration
The configuration holds a list of 1 to 100 servers. For each server you set:
- the host, the port (631 by default) and an optional display name;
- TLS and certificate verification (enabled by default);
- the username and password (stored as a secret);
- the timeout (10 s by default, from 1 to 120 s);
- the maximum number of jobs read per cycle (5,000 by default, up to 100,000);
- **Mock data** (off by default): generates fake printers, jobs and supply levels instead of contacting the server (see below), and the number of mock printers (5 by default, from 1 to 50).

### Mock data
With the switch on, [mock.py](cups_ipp/mock.py) replaces the IPP queries. Host, port, TLS and credentials are not used to connect, and `cups.server.up` is always 1. The data goes through the normal metric code, so every metric, dimension, topology entity and alert can be tried without a CUPS server. The output is deterministic for a given server name and time: printer attributes stay fixed, state and faults change at most every 5 minutes (some printers stop, report errors or warnings, or build up a backlog), and supply levels drain slowly.

Feature set: `default`.

## Topology
- Two entity types: **CUPS server** (`cups:server`) and **CUPS printer** (`cups:printer`). Each printer is linked to its server by a `CHILD_OF` relationship.
- Smartscape on Grail receives `EXT_CUPS_SERVER` and `EXT_CUPS_PRINTER` nodes, which OpenPipeline extracts from the metrics.
- Do not rename the `cups.printer.*` keys or the `cups.server` and `cups.printer` dimensions, or the metrics detach from their nodes.

## Metrics

### Server

| Metric | Content |
|---|---|
| `cups.server.up` | 1 if the IPP endpoint answers, 0 otherwise. Published even when the poll fails. |
| `cups.server.response_time` | Total duration of the three requests, in ms |
| `cups.server.printers` | Number of printers |
| `cups.server.jobs.active` | Jobs not yet completed |
| `cups.server.info` | Always 1, with the server attributes as `ipp.server.*` dimensions: CUPS version, IPP versions and features, character sets, languages, URI security and authentication, document formats |

### Printer

| Metric | Content |
|---|---|
| `cups.printer.state` | IPP state: 3 = idle, 4 = processing, 5 = stopped |
| `cups.printer.stopped` | 1 if the printer is stopped |
| `cups.printer.accepting_jobs` | 1 if the printer accepts jobs |
| `cups.printer.queued_jobs` | Queued jobs |
| `cups.printer.jobs` | Job count by state (`cups.job_state`: pending, held, processing, stopped), with 0 for absent states |
| `cups.printer.oldest_pending_job_age` | Age of the oldest pending job, in seconds |
| `cups.printer.errors` / `cups.printer.warnings` | 1 if `printer-state-reasons` contains an `*-error` or `*-warning` keyword |
| `cups.printer.marker_level` | Supply level in %, by `cups.marker`. Unknown (negative) levels are ignored. |
| `cups.printer.info` | Always 1, with the static IPP attributes as `ipp.printer.*` dimensions, including the raw `printer-geo-location` value. For a valid WGS-84 `geo:` URI, latitude and longitude are also published as `ipp.printer.geo.*` dimensions and as properties of the printer entity. |

The attributes published as dimensions come from a fixed list in [attributes.py](cups_ipp/attributes.py). Lists are comma-joined. Collections, binary values and empty values are dropped, and values are truncated to 200 characters. To stay within the OpenPipeline limit of 32 fields per node, the `printer-dns-sd-name` and `printer-uri-supported` properties remain in the metric dimensions but are not copied onto the Smartscape node; the two freed extraction slots are reused for the derived latitude and longitude. The lists must stay aligned with `metrics.pipeline.json`, which a test verifies.

## Out-of-the-box alerts
The four alerts exist in two forms, one for each kind of Dynatrace tenant: **classic** alert rules (`alerts:` in [extension.yaml](extension/extension.yaml), JSON files in [extension/alerts/](extension/alerts/)) and **platform** alert templates (`alertTemplates:`, a DQL query with an anomaly detector). Both use the same metrics, thresholds and wording. All four alerts use a static threshold and fire after 3 violating samples in a window of 5. Each one raises an event attached to the affected Smartscape entity (server or printer): `AVAILABILITY_EVENT` for the two availability alerts and `RESOURCE_CONTENTION_EVENT` for the stuck queue and low ink.

1. **CUPS printer stopped** (`AVAILABILITY_EVENT`): `cups.printer.stopped` above 0.
2. **CUPS print queue stuck** (`RESOURCE_CONTENTION_EVENT`): oldest pending job waiting for more than 900 s (15 min).
3. **CUPS printer low on ink** (`RESOURCE_CONTENTION_EVENT`): `cups.printer.marker_level` below 10% for any marker (one alert per `cups.marker`).
4. **CUPS server unreachable** (`AVAILABILITY_EVENT`): `cups.server.up` below 1, including when data is missing.

The classic rules are `printer-stopped.json`, `print-queue-stuck.json`, `printer-low-ink.json` and `server-unreachable.json`. They use the severities `AVAILABILITY` and `RESOURCE_CONTENTION` and are attached to the `dt.entity.cups:printer` or `dt.entity.cups:server` entity. Their units are `UNSPECIFIED` (stopped, up), `SECOND` (queue age) and `PERCENT` (marker level). A change to a threshold must be made in both forms.

## Dynatrace content shipped
- **Dashboards**: the classic `overview_dashboard.json` and the platform "CUPS IPP Metrics Overview" document. The classic dashboard follows the structure of the document (counts and active jobs, a server section, a printer section with the printers table, jobs by state, oldest job age and supply levels). It has no topology graph, printer map, variables, links or status coloring, which need DQL and Smartscape.
- **Alerts**: 4 classic alert rules and 4 platform alert templates (see above).
- **Screens** (6): category inventory, extension inventory, server and printer inventories, server and printer detail pages.
- **OpenPipeline**: one source and one pipeline for metrics, which feed Smartscape.

### Screenshots
**CUPS servers inventory and server details**

![CUPS servers inventory and server details](screenshots/CUPS-SERVER-inventory.png)

**CUPS printers inventory**

![CUPS printers inventory](screenshots/CUPS-PRINTER-inventory.png)

**CUPS IPP Metrics Overview dashboard**

![CUPS IPP Metrics Overview dashboard](screenshots/dashboard_cups-ipp-metrics-overview.png)

## Tests
The tests are in [tests/test_ipp.py](tests/test_ipp.py) and [tests/test_mock.py](tests/test_mock.py). To run them from the project root:

```
python -m unittest discover -s tests
```

### What is covered
- **Request building**: the IPP header and end tag are checked.
- **Response parsing**: a printer with state, job acceptance, multi-valued `printer-state-reasons` and markers. A `media-col` collection is correctly dropped.
- **Special types**: nested collections, date-time, resolution (`600x600dpi`) and range (`1-99`).
- **`info_dimensions`**: only allowed attributes are kept. Lists are comma-joined, booleans are lowercased, and collections and disallowed attributes are ignored.
- **Geolocation**: `printer_geo_dimensions` accepts only valid WGS-84 `geo:` URIs (latitude and longitude within bounds, `crs=wgs84` only).
- **OpenPipeline consistency**: [attributes.py](cups_ipp/attributes.py) and `metrics.pipeline.json` extract exactly the same `ipp.printer.*` and `ipp.server.*` fields. The test also checks the 32-field-per-node limit.
- **Client against a fake HTTP server**: `get_printers` and `get_jobs` are tested end to end against a local server.

### What is not covered
- The metric logic of `_poll`: per-printer job aggregation, oldest job age, errors and warnings, supply levels.
- The status handling of `query`: total or partial failure.
- Authentication, TLS and HTTP errors in the client.
- `get_server_attributes`.

## Points to watch
- **Per-request timeout**: the configured timeout applies to each request, not to the whole cycle. The total duration can therefore reach about three times that value.
- **Job cap**: `max_jobs` limits the number of jobs read. Beyond it, `cups.server.jobs.active` and the per-printer counters are underestimated.
- **Display name**: the display name (or else the host) becomes the `cups.server` dimension. Renaming it therefore creates new entities.
