# Build your own BoM warning cards in Home Assistant

The Bureau of Meteorology integration already publishes warning bulletins through a warnings sensor. You can use Home Assistant's **built-in Markdown card** to choose how those bulletins look on your dashboard, without installing a custom card, creating another sensor, or adding an API key.

These are starting points, not a prescribed warning layout. Each example reads the same warning data, so you can remove fields you do not want or add others for your use case.

## Before you start

1. Enable the **Warnings** sensor for your configured BoM location.
2. In **Developer Tools → States**, find its entity ID (for example, `sensor.adelaide_warnings`). Check that the sensor has a `warnings` attribute containing a list of warning records.
3. Edit your dashboard, add a **Markdown** card, and open its code editor. Paste one of the **complete card YAML** examples below.
4. Change the entity ID in the **first `{% set sensor = ... %}` line**. That is the only required edit per example.

All the examples use the current warning sensor attributes. Optional details such as `summary`, `safety_advice`, `river_heights` and `images` appear only when BoM supplied them and the relevant enrichment has succeeded. The Markdown card itself does not fetch anything from BoM.

> **What does a warning mean?** BoM broadcasts warning *bulletins*. A bulletin may cover several areas and may include active sections and cancellations in the same product. The appearance of a bulletin on your dashboard **does not confirm that your exact address is affected**. The examples intentionally do not treat `phase: cancelled` as proof that an entire mixed-area bulletin has been cancelled, and they do not calculate an authoritative location-specific “all clear”. Check the bulletin's areas, issue and expiry times, and BoM advice.

## Warning sensor data reference

This section describes **what Home Assistant actually receives** from the V2 warnings sensor in this branch. Use it when building your own cards or templates. It is not the raw BoM warning-details JSON: the integration maps the list response and, if enabled, adds selected information from the details response.

### Sensor state and attributes

The sensor **state** is the number of warning *records/bulletins* in the current list. It is **not** a count of warnings affecting your address, and it may include cancellation notices. For example, a state of `1` means the list contains one warning record.

The sensor's **attributes** contain the list and its metadata. This is a shortened example based on an Adelaide heatwave bulletin; text has been abbreviated for readability:

```yaml
response_timestamp: '2026-12-20T23:53:16Z'
attribution: Data provided by the Australian Bureau of Meteorology
warnings:
  - id: IDS21013
    issue_datetime_utc: '2026-12-20T04:12:30Z'
    expires_datetime_utc: '2026-12-21T10:12:30Z'
    title: Heatwave warning
    sub_title: South Australia
    severity_code:
      - CAN
    issue_type: Alert
    area_state_code: SA
    type: heatwave_warning
    type_code: WHW
    icon: mdi:thermometer-high
    short_title: Heatwave Warning
    issue_time: '2026-12-20T04:12:30Z'
    expiry_time: '2026-12-21T10:12:30Z'
    phase: cancelled
    enrichment_status: complete
    summary: Maximum temperatures in the high thirties to low forties...
    details: Severe heatwave warning for some districts; cancellation for others...
    safety_advice: Seek a place to keep cool...
friendly_name: Adelaide Warnings
```

The example is **historical**, not a current warning. It also illustrates why `phase` and `severity_code` alone are insufficient to interpret every district: this bulletin included an active severe heatwave warning **and** cancellations for other areas. The overall `phase` shown in the sensor did not preserve that distinction; the enriched `details` text did.

`response_timestamp` describes when the integration mapped the response, not when BoM issued every warning. `friendly_name` is a standard Home Assistant attribute. Other source fields may be present; the integration preserves non-null list fields rather than restricting every warning to one fixed schema.

### Fields on each `warnings` entry

**Base and mapped fields** are available without enabling warning enrichment, provided the relevant data exists in BoM's warning list:

| Field | Format | Meaning |
|---|---|---|
| `id` | String | BoM product identifier, for example `IDS21013`. |
| `title`, `sub_title` | Text | Bulletin heading and geographic subtitle, cleaned for display. |
| `type` | String | Normalised warning family, for example `heatwave_warning`; unrecognised codes may be retained. |
| `type_code` | String, when source is a code | Original warning type from BoM's list response, for example `WHW`, `WSW`, or `WCH`. Preserved exactly, including aliases such as `STW` and unknown codes. Not inferred from an already-normalised `type`. |
| `short_title` | Text, when mapped | Short label for recognised warning families. |
| `icon` | MDI icon string | Warning-family icon such as `mdi:thermometer-high`, with `mdi:alert` as the fallback. This is a *warning attribute*, not a separate entity. |
| `issue_datetime_utc` | Timestamp | Source issue time in UTC, when supplied. |
| `expires_datetime_utc` | Timestamp | Source expiry time in UTC, when supplied. |
| `issue_time`, `expiry_time` | Timestamp | Integration aliases of the corresponding source timestamps. |
| `issue_type` | String | BoM's list-level issue type, such as `Alert`; retained from the source. |
| `severity_code` | String or list | BoM severity code(s). These may summarise multiple areas and are not a location-specific severity assessment. |
| `phase` | String, when derived | List-level value derived from `issue_type` / cancellation codes. **Do not use this alone to decide whether all areas were cancelled.** |
| `area_state_code` | String | Source state/territory code, when provided. Not an address match. |
| `area_summary`, `phenomena_summary` | Text or list | Present only if supplied by the list response; lists retain their source order. |
| `warning_url` | HTTPS URL, when known | Public BoM warning link; currently generated only for mapped severe thunderstorm and marine wind products with valid IDs. |

**Optional enrichment fields** appear when **Enable Warning Enrichment** is on, BoM supplies the information, and a usable matching details response has been processed:

| Field | Format | Meaning |
|---|---|---|
| `enrichment_status` | String | Per-warning enrichment result; see below. |
| `summary` | Text | BoM bulletin summary from its details sections. |
| `details` | Text | Ordered section descriptions, including area labels and available predictions or flood status. May contain both active and cancelled-area statements. |
| `weather_situation` | Text | Weather situation supplied in the details response. |
| `safety_advice` | Text | Combined BoM safety advice, contact advice and instructions where present. |
| `next_issue` | Text | BoM's wording for the next planned bulletin. Not necessarily an ISO timestamp. |
| `validity_period` | Text | Human-readable validity period from BoM. |
| `reference_links` | List of HTTPS URLs | References identified in the details; these are links, not additional downloads. |
| `river_heights` | List of objects | Structured observations, for eligible flood warning sections only. |
| `images` | List of objects | Standalone image references explicitly supplied in the details; independent of local image caching. |

The parser strips supported HTML formatting from display text, decodes entities, retains paragraph/list structure where possible, and omits empty optional fields. Do not assume that every warning has every field, or that missing enrichment means the base warning is invalid.

### Nested arrays: river heights and images

An eligible flood bulletin might include observations structured like this (illustrative values):

```yaml
river_heights:
  - location: Example River gauge
    height: 3.42
    unit: m
    tendency: rising
    observation_time: '2026-12-20T04:00:00Z'
```

`location`, numeric `height` and `unit` are required for an observation to be published. `tendency` (`rising`, `falling`, or `steady`) and `observation_time` are included only when recognised in the source. These are **reported readings**, not property-level flood predictions.

When the BoM details contain a supported `link_image`, the image entry contains the following fields:

```yaml
images:
  - sequence: 1
    url: https://api.bom.gov.au/apikey/v1/products/IDQ21047
    content_type: image/png
    # The following two fields appear only if local caching is enabled:
    local_url: /media/local/bureau_of_meteorology/<entry_hash>/<content_sha256>.png
    cache_status: cached
```

Here the product URL and local path are **examples of the expected structure**, not guaranteed working image links. With image caching **off**, the `images` list still contains the source `url`, `sequence` and `content_type`; `local_url` and `cache_status` are absent. With caching enabled, `cache_status` can be `cached` or `unavailable`, and `local_url` appears only for a usable cached file. If the details do not reference any supported image, the entire `images` field is omitted. BoM WMTS forecast-map tiles are a separate media product and are **not** included in this `images` array by the current implementation.

### Understanding `enrichment_status`

| Value | Meaning |
|---|---|
| Field absent | Warning enrichment is disabled (or no enrichment ran on this snapshot). |
| `complete` | At least one usable enriched field was published. **Does not** guarantee images or river heights were present. |
| `unavailable` | No usable enriched fields currently available, for example an unsuccessful details request or no supported content. The base warning may still be present. |
| `not_applicable` | Enrichment is not applicable to that warning, for example because its revision cannot be validated or it has expired. |

Enrichment retrieves additional information about the **same warning bulletin**; it does not independently determine whether the bulletin applies to your street or property.

### Warning families available for card filtering

The mapper recognises these BoM codes and publishes the corresponding `type` values. Unknown families may still appear with an unmodified `type`:

| BoM type | `type` attribute | BoM type | `type` attribute |
|---|---|---|---|
| `WBU` | `bushwalkers_weather_alert` | `WCH` | `coastal_hazard_warning` |
| `WFW` | `fire_weather_warning` | `WFL` | `flood_warning` |
| `WFT` | `flood_watch` | `WFR` | `frost_warning` |
| `WHS` | `hazardous_surf_warning` | `WHW` | `heatwave_warning` |
| `WMS` | `marine_wind_warning` | `WOW` | `ocean_wind_warning` |
| `WRW` | `road_weather_alert` | `WST` | `severe_thunderstorm_warning` |
| `WSW` | `severe_weather_warning` | `WSG` | `sheep_graziers_warning` |
| `WTC` | `tropical_cyclone_warning` | `WTW` | `tsunami_warning` |

The mapper also recognises the legacy aliases `STW` and `SWW`. For example, `STW` remains `type_code: STW` even though `type` becomes `severe_thunderstorm_warning`. Use **`type`** for normalised-family filtering, or **`type_code`** for exact BoM-code include/exclude filters. `type_code` is not created when the incoming `type` is already a normalised family name. `severity_code` and `issue_type` remain separate fields.

### Important limitations for templates and automations

- **Bulletin, not address alert:** Receiving a bulletin does not prove that the location configured in Home Assistant is affected. Read the affected-area text and BoM advice.
- **Mixed cancellations:** Do not equate `phase: cancelled` or a `CAN` severity code with the absence of active sections elsewhere in the same bulletin. The flattened `details` text can describe both, but the original structured `warning.info` area-by-area sections are not currently exposed as a separate attribute.
- **Time matters:** Compare the supplied expiry timestamp with the current time when building your own *current bulletin* indicator. An expiry time alone does not determine whether the bulletin is cancellation-only.
- **Count is not severity:** A sensor state of `2` means two warning records, not two affected properties or necessarily two active hazards.
- **Storage limits:** Warning text remains in live attributes for Markdown cards. Home Assistant limits entity **state** strings to 255 characters; Recorder drops recorded attributes when their combined JSON is over 16 KiB. This is a history limitation, not a 16 KiB limit on each live warning. See [Home Assistant's state and attribute guidance](https://contributors.home-assistant.io/core/entities/state-attributes/).

### Optional companion cards for richer layouts

The built-in Markdown card is the **starting point**, not the only way to display BoM warnings. A third-party *companion card*—like a purpose-built warning card—can use the **same existing warning sensor** while providing a more polished, reusable interface. For example, a companion card could offer expandable bulletin sections, consistent warning-family icons, better handling of lengthy safety advice, and dedicated layouts for flood readings or available image references.

A custom card **cannot resolve limitations in the underlying warning information**. It does not establish whether a bulletin affects an exact address, turn a partial cancellation into an all-clear, or remove Home Assistant's Recorder limits. More advanced visualisation also comes with a trade-off: users must install and maintain the third-party card, whereas the Markdown examples work with Home Assistant's built-in features.

**Which should I use?** Start with a Markdown example if you want something easy to copy and adapt. Consider a companion card if you need a consistent, interactive warning layout across dashboards. Either way, the integration's warning sensor remains the source of truth.

For a quick look at the actual structure on your instance, open **Developer Tools → Template** and enter:

```jinja2
{{ state_attr('sensor.adelaide_warnings', 'warnings') | to_json(pretty_print=True) }}
```

Replace only `sensor.adelaide_warnings` with your sensor. The following card examples demonstrate how to use these fields without creating extra entities.

## Example 1 — Simple warning bulletin list

Shows how many bulletins are in the sensor, then lists their titles, summaries and expiry timestamps. This is a practical first card; it does not attempt to classify warnings as affecting a particular location.

```yaml
type: markdown
content: |
  {% set sensor = 'sensor.adelaide_warnings' %}
  {% set warnings = state_attr(sensor, 'warnings') or [] %}
  ## BoM warning bulletins

  {% if not has_value(sensor) %}
  Warning information is currently unavailable.
  {% elif not warnings %}
  No warning bulletins currently returned by BoM.
  {% else %}
  **{{ warnings | count }} bulletin(s) returned**

  {% for w in warnings %}
  ### {{ w.get('short_title') or w.get('title') or 'Warning' }}
  {% if w.get('sub_title') %}**Area:** {{ w['sub_title'] }}
  {% endif %}
  {% if w.get('summary') %}{{ w['summary'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('expires_datetime_utc') %}**Expires (UTC):** {{ w['expires_datetime_utc'] }}
  {% endif %}
  {% endfor %}
  {% endif %}
```

**Without enrichment:** The titles and expiry times still appear when BoM provides them. Summaries are omitted when unavailable.

## Example 2 — Detailed bulletin layout

Shows the fields commonly useful for a custom warning display. You can remove any sections you do not want. With enrichment disabled or unavailable, the card still renders the basic title and available timestamps.

```yaml
type: markdown
content: |
  {% set sensor = 'sensor.adelaide_warnings' %}
  {% set warnings = state_attr(sensor, 'warnings') or [] %}
  ## BoM warning details

  {% if not has_value(sensor) %}
  Warning information is currently unavailable.
  {% elif not warnings %}
  No warning bulletins currently returned by BoM.
  {% else %}
  {% for w in warnings %}
  ### {{ w.get('short_title') or w.get('title') or 'Warning' }}
  {% if w.get('sub_title') %}**Area:** {{ w['sub_title'] }}
  {% endif %}
  {% if w.get('issue_time') %}**Issued (UTC):** {{ w['issue_time'] }}
  {% endif %}
  {% if w.get('expiry_time') %}**Expires (UTC):** {{ w['expiry_time'] }}
  {% endif %}
  {% if w.get('validity_period') %}**Validity:** {{ w['validity_period'] }}
  {% endif %}

  {% if w.get('summary') %}**Summary**

  {{ w['summary'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('details') %}**Affected areas / bulletin details**

  {{ w['details'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('weather_situation') %}**Weather situation**

  {{ w['weather_situation'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('safety_advice') %}**Safety advice**

  {{ w['safety_advice'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('next_issue') %}**Next issue:** {{ w['next_issue'] }}
  {% endif %}
  {% if w.get('reference_links') %}**Further information**
  {% for url in w['reference_links'] %}
  - [{{ url }}]({{ url }})
  {% endfor %}
  {% endif %}
  {% if w.get('images') %}**Available warning images**
  {% for image in w['images'] %}
  - [View image {{ image.get('sequence', loop.index) }}]({{ image['url'] }})
  {% endfor %}
  {% endif %}
  ---
  {% endfor %}
  {% endif %}
```

**Image note:** The links above use the *original BoM URLs* exposed by enrichment; they do not require local image caching. If the bulletin has no image references, no image links will appear. Separate BoM forecast map tiles are not currently discovered by this warning-details field.

## Example 3 — Flood bulletins and reported river heights

This is an example of a use-case-specific layout. It shows only records classified as `flood_warning`. If structured river observations are available, they are listed beneath the bulletin; otherwise the bulletin remains visible.

```yaml
type: markdown
content: |
  {% set sensor = 'sensor.adelaide_warnings' %}
  {% set warnings = state_attr(sensor, 'warnings') or [] %}
  {% set floods = warnings | selectattr('type', 'equalto', 'flood_warning') | list %}
  ## BoM flood bulletins

  {% if not has_value(sensor) %}
  Warning information is currently unavailable.
  {% elif not floods %}
  No flood warning bulletins in the current warning list.
  {% else %}
  {% for w in floods %}
  ### {{ w.get('short_title') or w.get('title') or 'Flood warning' }}
  {% if w.get('summary') %}{{ w['summary'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('details') %}{{ w['details'] | replace('\n', '  \n') }}
  {% endif %}
  {% if w.get('river_heights') %}**Reported river heights**
  {% for river in w['river_heights'] %}
  - **{{ river.get('location', 'Site') }}:** {{ river.get('height', 'not available') }} {{ river.get('unit', '') }}{% if river.get('tendency') %} ({{ river['tendency'] }}){% endif %}{% if river.get('observation_time') %} — observed {{ river['observation_time'] }}{% endif %}
  {% endfor %}
  {% endif %}
  {% if w.get('next_issue') %}**Next issue:** {{ w['next_issue'] }}
  {% endif %}
  ---
  {% endfor %}
  {% endif %}
```

This example deliberately displays **BoM-reported river observations**; it does not decide whether a particular river height constitutes flooding at your property.

## Customise these cards

- Remove unwanted blocks (for example, the `safety_advice` section) or change the headings to suit your dashboard.
- To focus on another mapped warning family, change the `flood_warning` filter in Example 3 to a warning type present in your sensor, such as `heatwave_warning`, and replace the river-height section with relevant fields.
- For troubleshooting, open **Developer Tools → Template** and inspect the `warnings` attribute with `{{ state_attr('sensor.adelaide_warnings', 'warnings') }}`. Substitute your own entity ID.
- A missing field is usually normal: not every BoM bulletin contains the same information, and detailed fields depend on optional warning enrichment. Do not assume that `enrichment_status: complete` means image references exist.
- The examples use Markdown cards only. They do not create template entities, binary sensors or automations.

### A note on “active warning” indicators

A warning **present** count is not the same as a warning **affecting my address**. A simple `phase != cancelled` filter is also unsafe: a single bulletin can contain both a renewed severe warning and cancellations for other districts. Determining whether a bulletin contains *only* cancellations requires reliable section-level information; the overall phase alone can be misleading. Expiry must also be considered before describing a bulletin as current. For that reason, these display templates expose the bulletin rather than assigning a potentially misleading `on`/`off` safety indication.

### Home Assistant limits

Markdown cards display the **live** warning attributes. Home Assistant entity states are limited to 255 characters, and Recorder may omit attributes from a historical state when their combined size exceeds 16 KiB. A large `warnings` array can still be useful in live dashboards; the limitation primarily affects stored history. Avoid copying entire warning arrays into multiple new entities just to change their presentation.

### Home Assistant references

- [Built-in Markdown card](https://www.home-assistant.io/dashboards/markdown/)
- [Template syntax and functions](https://www.home-assistant.io/docs/templating/)
- [Working with states and attributes](https://www.home-assistant.io/docs/templating/states/)
- [Entity states and attributes / Recorder limitations](https://contributors.home-assistant.io/core/entities/state-attributes/)
