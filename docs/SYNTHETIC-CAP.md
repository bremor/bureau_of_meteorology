# Synthetic-CAP alerts

> **Warning:** Synthetic-CAP is generated locally from the Bureau of Meteorology
> (BOM) warning API. It is not the official BOM CAP XML warning product
> distributed via FTP services, and is not CAP v1.2 or CAP-AU conformant.
> Information may be incomplete or delayed. Do not rely on it as a primary
> emergency warning or life-safety notification system. Consult official BOM
> warnings and relevant emergency services. Unavailable data is not an all-clear.

## Mapping contract

The mapper consumes the existing normalised, active-warning snapshot. It adds
no requests, polling or dependencies. It returns one flat record per active
warning, preserving order and duplicates. The planned optional sensor will use
an `alerts` array and a state equal to its length, similar to the existing
warnings sensor. This stage implements the mapper only; the optional entity,
configuration and card projection are not yet available.

Illustrative record (not a live warning):

```yaml
identifier: "synthetic-bom:IDQ20850:2026-12-27T05:00:00+00:00"
source: Bureau of Meteorology
senderName: Bureau of Meteorology
language: en-AU
sent: "2026-12-27T05:00:00+00:00"
expires: "2026-12-28T05:00:00+00:00"
msgType: Update
event: Flood Warning
headline: Synthetic major flood warning
severity: Severe
urgency: Unknown
certainty: Unknown
awareness_level: "3; orange; Severe"
areaDesc: Area A; Area B
eventCode:
  - valueName: BOM:TypeCode
    value: WFL
parameter:
  - valueName: BOM:ProductID
    value: IDQ20850
  - valueName: BOM:WarningType
    value: flood_warning
  - valueName: BOM:SeverityCode
    value: MAJ
  - valueName: BOM:Phase
    value: update
  - valueName: BOM:IssueType
    value: Update
  - valueName: BOM:State
    value: QLD
```

| Field | Source / interpretation |
| --- | --- |
| `identifier` | Local revision ID, not an official CAP identifier. Requires a supported BOM product ID and valid issue instant. |
| `source`, `senderName` | BOM attribution; no claim about the official CAP sender identity. |
| `language` | Local default `en-AU`. |
| `sent`, `expires` | Valid offset-aware source times, normalised to UTC. Missing, conflicting, invalid or unsupported sub-microsecond times are omitted. |
| `msgType` | Local Alert/Update mapping from source issue type when not contradicted by a cancellation phase. Not an official CAP lifecycle. |
| `event` | Normalised BOM `short_title`, falling back to `title`. Omitted if neither is usable; no separate hazard vocabulary. |
| `headline` | Normalised BOM title. |
| `severity` | Product-specific conversion described below. |
| `urgency`, `certainty` | `Unknown` initially; insufficient source evidence for further classification. |
| `awareness_level` | Local presentation extension, not an official BOM or MeteoAlarm classification. |
| `areaDesc` | Source area descriptions in order, joined with `; `. Not a hazard polygon or exact location determination. |
| `eventCode` | Original source `type_code`, in a local `BOM:TypeCode` pair. No reverse mapping from the long warning type. |
| `description` | Available summary, weather situation and details, in order, with exact duplicate text removed. |
| `instruction` | Available enriched safety advice. |
| `web` | Supplied official warning URL with a supported HTTPS BOM path and matching product ID. No URL discovery. |
| `parameter` | Local `BOM:` metadata pairs for product ID, normalised warning type, source severity codes, phase, issue type, state, phenomena, next issue and validity period. |

Missing optional fields are omitted. `event` is the standard CAP event field;
`eventCode` is separate and preserves the raw source classification. If no usable
source title is available, the active warning is retained without `event` rather
than inventing a hazard label. Unsupported fields include official sender,
status, scope, category, references, effective/onset, response type and
geocodes/polygons. No `info` hierarchy, CAP XML, resources, raw payload, image
bytes or river-height duplication is produced. The flat structure and missing
mandatory CAP fields mean that this is not a valid CAP message.

## Severity and activity

Severity conversion follows the product-specific rules in BOM's Warning
Products User Guide, Appendix A, Table 23. For example, fire weather `EXT`
means `Severe` in this conversion, while `CAT` maps to `Extreme`; flood `MAJ`
maps to `Severe`. Marine `STR` and `GALE` map to `Moderate`. Standard storm
severity `STD` remains `Unknown` for WST/WSW. `Unknown` does not mean low risk.

For flood watch, the initial mapping applies only to NSW. Final flood products
have `Unknown` severity, not necessarily inactive status. For mixed active
severity codes, all must resolve to the same known classification; otherwise
severity is `Unknown`. Cancellation codes (`CAN`) are ignored for aggregate
severity only when usable active codes are also present. Malformed codes and
unknown combinations produce `Unknown`. Source codes remain visible in
parameters. Heatwave and tsunami special severity rules, cyclone watch/warning
urgency and more advanced timeline mapping remain deferred pending evidence.

Activity is handled independently by the shared warning activity helper.
Expired and conclusively cancelled records are excluded. Final or partially
cancelled records can remain active. Duplicate IDs are preserved. Removal from
the snapshot is not an official cancellation message. Expiry is evaluated on
coordinator refreshes, not a separate timer. Do not treat missing or unavailable
snapshots as empty lists.

## Awareness level compatibility extension

`awareness_level` is the sole MeteoAlarm-inspired compatibility extension.
It is a local presentation mapping and does not change the underlying CAP
severity.

| Severity | `awareness_level` |
| --- | --- |
| Minor | `2; yellow; Moderate` |
| Moderate | `2; yellow; Moderate` |
| Severe | `3; orange; Severe` |
| Extreme | `4; red; Extreme` |
| Unknown | Omitted |

Minor and Moderate share yellow as a local UI convention. Unknown severity is
never assigned green or a fabricated level.

`awareness_type` is deliberately not emitted. Use the standard CAP `event`
field for the human-readable hazard label, and `eventCode` for the raw BOM
classification. No European hazard-code lookup is maintained. Card support
requires separate runtime validation of the planned flat binary-sensor
projection, including the event fallback, unknown severity and missing event;
this array alone is not a MeteoAlarm-compatible binary sensor.

## Size and limitations

Compact UTF-8 JSON measurements for synthetic `alerts` arrays (including the
`alerts` key, excluding HA entity metadata): one base flood record 807 bytes;
one enriched record with four text fields of 50 short repeated phrases each
4,645 bytes; five such enriched records 23,177 bytes. These are sample sizes,
not maximum payload sizes or Recorder limits. No arbitrary alert truncation is
implemented. Recorder behaviour and card rendering are release gates for the
entity integration stage.

## References

- [Official BOM warnings](https://www.bom.gov.au/weather-and-climate/warnings)
- [BOM Warning Products User Guide](https://www.bom.gov.au/catalogue/Bureau_of_Meteorology_warning_products_user_guide.pdf), Appendix A
- [BOM CAP-AU information](https://www.bom.gov.au/metadata/CAP-AU/About.shtml)
- [OASIS CAP v1.2](https://docs.oasis-open.org/emergency/cap/v1.2/CAP-v1.2-os.html)
- [MeteoAlarm warning classifications](https://api.meteoalarm.org/edr/v1/collections/warnings?f=html)
