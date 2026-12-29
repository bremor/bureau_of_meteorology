# Synthetic-CAP alerts

> **Warning:** Synthetic-CAP is generated locally from the Bureau of Meteorology
> (BOM) warning API. It is not the official BOM CAP XML warning product
> distributed via FTP services, and is not CAP v1.2 or CAP-AU conformant.
> Information may be incomplete or delayed. Do not rely on it as a primary
> emergency warning or life-safety notification system. Consult official BOM
> warnings and relevant emergency services. Unavailable data is not an all-clear.

## Configuration

In setup or Configure, enable warning sensors on the sensor selection screen.
On the **warnings sensor** screen (`warnings_basename`), set the basename and
select **Enable Synthetic-CAP alerts**. The option defaults to off, including
for existing entries. Warning Enrichment is an independent checkbox on this
same screen. Leave enrichment off for base-only alerts; the optional warning
image screen is shown only when enrichment is enabled. Synthetic-CAP never
requires or initiates additional API requests.

For a warnings basename of `Home`:

| Entity | State | Enablement |
| --- | --- | --- |
| `sensor.home_warnings` | Existing list count | Warnings enabled; unchanged |
| `binary_sensor.home_active_warnings` | On/off | Warnings enabled |
| `sensor.home_synthetic_cap_alerts` | Active record count | Warnings and Synthetic-CAP enabled |

Actual entity IDs depend on Home Assistant's registry. Disabling Synthetic-CAP
removes the optional sensor and its binary-sensor presentation attributes on
reload. Disabling warnings clears the Synthetic-CAP setting. Registry entries
explicitly disabled by the user are preserved under the existing cleanup policy.
No config-entry migration is required.

## Mapping contract

The mapper consumes the existing normalised, active-warning snapshot. It adds
no requests, polling or dependencies. It returns one flat record per active
warning, preserving order and duplicates. The optional sensor exposes an
`alerts` array and a state equal to its length, similar to the existing
warnings sensor. The coordinator transforms the shared active snapshot once
per refresh, only when Synthetic-CAP is enabled. Valid clear yields state `0`
and `alerts: []`. Failed/unavailable data yields an unavailable state and no
`alerts` attribute, not a valid zero. Snapshot attributes are copied on read.
Metadata includes `schema_version: "1.0"`, `cap_version: "1.2"` (reference only),
`synthetic: true`, `derived: true`, `source_format: bom_api` and attribution.
With enrichment off, only available base-list fields are mapped. Enrichment
may add description and instruction without changing the activity count.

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
classification. No European hazard-code lookup is maintained.

## Platinum Weather Card Plus Charts

When Synthetic-CAP is enabled, the active warnings binary sensor also exposes
`synthetic`, `warning_count`, and the available `event`, `headline`, `severity`,
`expires`, `awareness_level` and `description` fields for one representative
alert. It does not duplicate the alert array. The highest known CAP severity
is selected; ties retain source order. If all are unknown, the first
record is selected without a fabricated awareness level. This is a presentation
choice, not a risk assessment. Other alerts remain in the numeric sensor.
When clear, only `synthetic: true` and `warning_count: 0` remain. When unavailable
or disabled, no presentation attributes are exposed.

The `description` attribute provides detailed warning text for the card tooltip.
Enable **Warning Enrichment** to retrieve the summary, weather situation and
warning details used by this field. The same combined, deduplicated description
from the selected Synthetic-CAP alert is exposed on the binary sensor. If no
usable text is available, the attribute is omitted rather than using text from
another warning. Synthetic-CAP itself remains independent of enrichment and
adds no API requests beyond the existing enrichment process.

Example card configuration (validate with your installed card version):

```yaml
type: custom:platinum-weather-card-plus-charts
entity_warning: binary_sensor.home_active_warnings
```

This is a compatibility projection, not full MeteoAlarm support. The card must
handle `event` without `awareness_type` and must not interpret omitted
`awareness_level` as an all-clear. Runtime rendering, particularly for unknown
severity and missing titles, remains unverified. Use the full alerts sensor
or official warnings to inspect all returned hazards.

## Size and limitations

Compact UTF-8 JSON measurements for synthetic `alerts` arrays (including the
`alerts` key, excluding HA entity metadata): one base flood record 807 bytes;
one enriched record with four text fields of 50 short repeated phrases each
4,645 bytes; five such enriched records 23,177 bytes. These are sample sizes,
not maximum payload sizes or Recorder limits. No arbitrary alert truncation is
implemented. Recorder may store repeated attribute payloads. If history of
these alerts is not required, consider excluding the optional entity from
Recorder via Home Assistant configuration:

```yaml
recorder:
  exclude:
    entities:
      - sensor.home_synthetic_cap_alerts
```

The binary sensor now also exposes the selected alert description when
available. This duplicates only one text field, but the additional attribute
size depends on the warning. If needed, also exclude the binary sensor from
Recorder (this removes its on/off history).

Merge this into any existing Recorder configuration. This does not affect live
state, but removes Recorder history for excluded entities. Recorder runtime
behaviour and card rendering remain release validation gates; no size ceiling
is claimed.

## References

- [Official BOM warnings](https://www.bom.gov.au/weather-and-climate/warnings)
- [BOM Warning Products User Guide](https://www.bom.gov.au/catalogue/Bureau_of_Meteorology_warning_products_user_guide.pdf), Appendix A
- [BOM CAP-AU information](https://www.bom.gov.au/metadata/CAP-AU/About.shtml)
- [OASIS CAP v1.2](https://docs.oasis-open.org/emergency/cap/v1.2/CAP-v1.2-os.html)
- [MeteoAlarm warning classifications](https://api.meteoalarm.org/edr/v1/collections/warnings?f=html)
