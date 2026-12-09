# Bureau of Meteorology API documentation

This document describes undocumented BoM JSON APIs that back <https://www.bom.gov.au/> and BoM mobile clients. These APIs may change without notice.

Examples are trimmed responses for Australian locations.

## New place/grid/station API

The active integration uses the newer place/grid/station API through
`custom_components/bureau_of_meteorology/PyBoM/api_client.py` and
`custom_components/bureau_of_meteorology/PyBoM/new_collector.py`. It supports
endpoints under:

- <https://api.bom.gov.au/apikey/v1>

### 1) Find candidate places

Endpoint:

- GET /locations/places/autocomplete

Typical query parameters used by the client:

- name: Darwin City NT
- limit: 5
- website-sort: true
- include-states: true
- include-districts: true

Sample output (trimmed):

```json
{
  "candidates": [
    {
      "id": "o6051889726",
      "coordinate": {
        "longitude": 130.844442,
        "latitude": -12.460834
      },
      "gridcells": {
        "forecast": {
          "x": 316,
          "y": 651
        }
      },
      "name": "Darwin City",
      "state": "NT",
      "timezone": "Australia/Darwin",
      "type": "place"
    }
  ]
}
```

### 2) Resolve a place from coordinates

Endpoint:

- GET /locations/places/search

Typical query parameters used by the website and the location-selection client:

- coordinate: `"130.844,-12.461"`
- filter: type:place,nearby_type:bom_stn
- radius: 100000
- website-sort: true

The coordinate parameter is a quoted comma-separated pair in longitude,
latitude order, rounded to three decimal places by the website. The quotes
are part of the parameter value and should be URL-encoded by the HTTP client.

Example URL (coordinate-only request verified by a supplied response):

- <https://api.bom.gov.au/apikey/v1/locations/places/search?coordinate=%22130.844,-12.461%22>

Sample output (trimmed):

```json
{
  "coordinate_information": {
    "gridcells": {
      "forecast": {
        "x": 316,
        "y": 651
      }
    },
    "timezone": "Australia/Darwin"
  },
  "place": {
    "id": "o6051889726",
    "name": "Darwin City",
    "state": "NT",
    "coordinate": {
      "longitude": 130.844442,
      "latitude": -12.460834
    },
    "gridcells": {
      "forecast": {
        "x": 316,
        "y": 651
      }
    },
    "timezone": "Australia/Darwin",
    "type": "place",
    "distance": 51.40936,
    "location_hierarchy": {
      "public_district": {
        "aac": "NT_PW001",
        "description": "Daly"
      },
      "fire_district": {
        "aac": "NT_FW001",
        "description": "Darwin and Adelaide River"
      },
      "locality_fcst": {
        "aac": "NT_PT001",
        "description": "Darwin"
      },
      "precis_fcst": {
        "aac": "NT_PT001",
        "description": "Darwin"
      },
      "nearest": {
        "id": "bnt_pt001",
        "name": "Darwin",
        "type": "place",
        "distance": 235.29156
      },
      "nearby": [
        {
          "id": "14072",
          "name": "Darwin Harbour",
          "type": "bom_stn",
          "distance": 1227.6823
        },
        {
          "id": "o4075042716",
          "name": "Stuart Park",
          "type": "place",
          "distance": 1400.6909
        }
      ]
    }
  }
}
```

The response contains the grid and timezone for the requested coordinates
(`coordinate_information`) and a resolved named location (`place`). The
named place has its own coordinates, grid, timezone, distance in metres and
location hierarchy. The coordinate-only response can contain both named
places and observation stations under `nearest` and `nearby`; `nearest` is
not necessarily an observation station. Use the station-filtered place details
endpoint below to obtain the station candidates.

The website's forecast selection logic observed in the captured JavaScript is:

- If `place.distance` is present and is 12000 metres or less, use the grid
  and timezone from `place`.
- Otherwise, use the grid and timezone from `coordinate_information`.

A separate coordinate-only response for Upper Coomera returned place ID
`o3674457913`, forecast grid `693, 343`, timezone `Australia/Brisbane` and
precis forecast area `QLD_PT072`. In both supplied responses the coordinate
and named-place grids matched; differing grids for remote locations have not
been verified with a live response.

The endpoint and unfiltered response structure were verified with supplied
browser responses on 10 December 2026. The additional query parameters,
coordinate formatting and 12 km rule were identified in the website
JavaScript captured in the HAR on that date. The filtered coordinate-search
request itself was not captured or live-verified in the supplied evidence.

### 3) Resolve canonical place details

Endpoint:

- GET /locations/places/details/place/{place_id}

Example URL values:

- place_id: o6051889726
- filter: nearby_type:bom_stn,elevation:300,capability:SENSOR_TEMPERATURE_DB,match_coastal_status:true
- radius: 100000
- nearby_limit: 10

Sample output (trimmed):

```json
{
  "place": {
    "id": "o6051889726",
    "name": "Darwin City",
    "timezone": "Australia/Darwin",
    "coordinate": {
      "longitude": 130.844442,
      "latitude": -12.460834
    },
    "gridcells": {
      "forecast": {
        "x": 316,
        "y": 651
      }
    },
    "location_hierarchy": {
      "metropolitan": [
        {
          "aac": "NT_ME006",
          "description": "Darwin"
        },
        {
          "aac": "NT_ME001",
          "description": "Darwin Area"
        }
      ],
      "precis_fcst": {
        "aac": "NT_PT001",
        "description": "Darwin"
      },
      "nearest": {
        "id": "14072",
        "name": "Darwin Harbour",
        "type": "bom_stn",
        "distance": 1239.288
      },
      "nearby": [
        {
          "id": "14318",
          "name": "East Point",
          "distance": 5866.6597
        },
        {
          "id": "14015",
          "name": "Darwin Airport",
          "distance": 6640.5645
        }
      ]
    }
  }
}
```

The `nearest` and `nearby` entries in the station-filtered response identify
observation station candidates. Distances are measured from the named place,
in metres, rather than from the original user-entered coordinates. A station
ID is used for the observations endpoint and does not replace the forecast
place, grid or warning coordinates.

The BoM website was observed requesting place details with these parameters:

- filter: nearby_type:bom_stn,elevation:500,capability:SENSOR_TEMPERATURE_DB
- radius: 100000
- nearby_limit: 10

The website request was captured for Hope Island (`o4316564809`) on
10 December 2026. The integration's filter shown above uses a 300 m elevation
parameter and includes `match_coastal_status:true`. The website request uses
500 and does not specify that coastal-status filter. Different filters can
produce different station lists; the supplied evidence does not establish a
station-selection defect for the same location. The integration's existing
filter has been retained in the location-selection change.

### 4) Forecast data (grid-based)

Endpoints:

- GET /forecasts/daily/{x}/{y}?timezone={timezone}
- GET /forecasts/1hourly/{x}/{y}?timezone={timezone}
- GET /forecasts/3hourly/{x}/{y}?timezone={timezone}
- GET /forecasts/astro/{lon}/{lat}
- GET /forecasts/texts?aac={aac}&timezone={timezone}

The text endpoint also accepts multiple `aac` parameters in one request, for
example `?aac=NSW_PW005&aac=NSW_FW004&aac=NSW_MW009&timezone=Australia%2FSydney`.
Depending on the requested areas, its raw response can include fire danger,
UV advice, and coastal wind and sea conditions. The integration maps fire
danger when present, but does not expose every text field as a sensor.
The collector selects nonempty codes from forecast-related place hierarchy
fields (region, public district, coast, marine coast, fire district,
metropolitan, locality forecast, and precis forecast). Codes for unrelated
services, such as flood watches and tides, are not valid text forecast inputs.

Example values for Darwin City:

- x: 316
- y: 651
- timezone: Australia/Darwin
- lon/lat: 130.844442, -12.460834
- text aac (area): NT_ME001

Daily sample output (trimmed):

```json
{
  "meta": {
    "issue_time_utc": "2026-07-21T10:33:26Z",
    "issue_time_next_utc": "2026-07-21T20:00:00Z",
    "local_timezone": "Australia/Darwin"
  },
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-07-21T14:30:00Z",
        "atm": {
          "surf_air": {
            "temp_max_cel": 30.800001,
            "temp_min_cel": 18.0,
            "precip": {
              "any_probability_percent": 2.0,
              "exceeding_50percentchance_total_mm": 0.0
            },
            "weather": {
              "icon_code": 1
            },
            "radiation": {
              "uv_clear_sky_max_code": 8.993267,
              "uv_period_start": "2026-07-22T00:10:00Z",
              "uv_period_end": "2026-07-22T06:30:00Z"
            }
          }
        },
        "astro": {
          "sunrise_utc": null,
          "sunset_utc": null
        }
      }
    ]
  }
}
```

1-hourly sample output (trimmed):

```json
{
  "meta": {
    "issue_time_utc": "2026-07-21T10:50:02Z",
    "local_timezone": "Australia/Darwin"
  },
  "fcst": [
    {
      "date_utc": "2026-07-21T14:30:00Z",
      "1hourly": [
        {
          "time_utc": "2026-07-21T15:00:00Z",
          "atm": {
            "surf_air": {
              "temp_cel": 18.4,
              "temp_apparent_cel": 19.7,
              "hum_relative_percent": 97.5,
              "wind": {
                "dirn_10m_deg_t": 182.3,
                "speed_10m_avg_mps": 2.222,
                "gust_speed_10m_max_mps": 3.601
              },
              "radiation": {
                "uv_clear_sky_code": 0.0
              }
            }
          }
        }
      ]
    }
  ]
}
```

Astro sample output (trimmed):

```json
{
  "meta": {
    "local_timezone": "Australia/Darwin"
  },
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-07-21T14:30:00Z",
        "astro": {
          "sunrise_utc": "2026-07-21T21:38:16Z",
          "sunset_utc": "2026-07-22T09:08:10Z"
        }
      }
    ]
  }
}
```

Forecast text sample output (trimmed):

```json
{
  "meta": {
    "issue_time_utc": "2026-07-21T10:45:26Z",
    "local_timezone": "Australia/Darwin"
  },
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-07-21T14:30:00Z",
        "atm": {
          "surf_air": {
            "radiation": {
              "advice_summary": {
                "metropolitan_text": "Sun protection 9:40am to 4:00pm, UV Index predicted to reach 8 [Very High]"
              }
            },
            "weather": {
              "metropolitan_text": "Sunny. Light winds becoming east to southeasterly 15 to 20 km/h in the morning then becoming light in the middle of the day."
            }
          }
        }
      }
    ]
  }
}
```

### 5) Observations data (station-based)

Latest observations:

- GET /observations/latest/{station_id}/atm/surf_air?include_qc_results=false

Darwin station example used for sample:

- station_id: 14015 (Darwin Airport)

Sample output (trimmed):

```json
{
  "stn": {
    "identity": {
      "bom_stn_num": 14015,
      "bom_stn_name": "Darwin Airport",
      "wmo_stn_id": 94120
    },
    "location": {
      "lat_dec_deg": -12.4239,
      "long_dec_deg": 130.8925,
      "timezone": "Australia/Darwin"
    }
  },
  "obs": {
    "datetime_utc": "2026-07-21T11:00:00Z",
    "temp": {
      "dry_bulb_1min_cel": 23.6,
      "apparent_1min_cel": 26.21,
      "dry_bulb_max_cel": 30.0,
      "dry_bulb_min_cel": 23.5,
      "rel_hum_percent": 80.0
    },
    "wind": {
      "speed_10m_mps": 1.646,
      "dirn_10m_ord": "WSW",
      "gust_speed_10m_max_mps": 8.231
    },
    "precip": {
      "since_0900lct_total_mm": 0.0
    }
  }
}
```

Additional endpoints supported by the client:

- GET /observations/recent/{station_id}/atm/surf_air?from_time_utc={start}&to_time_utc={end}&duration={interval}&include_qc_results=false
- GET /observations/extremes/latest/atm/surf_air?bom_stn_num={station_id}
- GET /observations/latest-list/atm/surf_air?bom_stn_num={station_id}&bom_stn_num={station_id}&include_qc_results=false

The website's Past view requests 72 hours of recent observations with
`duration=PT30M`. Recent results are grouped by day under `obs_recent`;
extremes include temperature, rainfall and wind; and the latest-list endpoint
returns an `obs_list` for multiple stations.

The station used for recent observations can differ from the one used for
current observations. The client accepts the station ID explicitly.

### 6) Tidal forecasts

Endpoint:

- GET /forecasts/tidal/{aac}

The area's `location_hierarchy.tidal_location.aac` in place details can be
used to select the tidal location. For example, Adelaide's place details
identified `SA_TP017` for Glenelg. The response groups predicted tides by day:

```json
{
  "fcst": {
    "daily": [
      {
        "date_utc": "2026-12-08T13:30:00Z",
        "tide": [
          {
            "height_m": 2.33,
            "datetime_utc": "2026-12-08T18:34:00Z",
            "type": "high"
          }
        ]
      }
    ]
  }
}
```

### 7) Warnings data (coordinate-based)

Endpoint:

- GET /warnings/list?area_type=coordinate&area_code={lon},{lat}

The client truncates each coordinate toward zero to two decimal places. For
example, `151.2048,-33.8593` becomes `151.20,-33.85`, matching the precision
observed in the Sydney website request. The effect of this choice near warning
boundaries has not been verified.

Darwin example request values:

- area_code: 130.84,-12.46

Sample output:

```json
{
  "warnings": []
}
```

Populated warning list sample output (trimmed):

```json
{
  "warnings": [
    {
      "id": "IDD21013",
      "issue_datetime_utc": "2026-12-09T03:45:14Z",
      "expires_datetime_utc": "2026-12-10T09:45:14Z",
      "title": "Heatwave warning",
      "sub_title": "Northern Territory",
      "area_summary": null,
      "phenomena_summary": null,
      "severity_code": [
        "SEV"
      ],
      "issue_type": "Alert",
      "type": "WHW",
      "area_state_code": "NT",
      "link_details": null,
      "disturbance_name": null,
      "disturbance_type": null,
      "incident_refs": null,
      "dist_title": null
    }
  ]
}
```

Warning details:

- GET /warnings/warning/{product_id}

Example product ID: IDQ21035 (severe thunderstorm warning).

Sample output (trimmed):

```json
{
  "ref": {
    "product": {
      "number": "IDQ21035",
      "type": "W",
      "link": null
    },
    "status": "O",
    "service": "WSW",
    "sub_service": "WST",
    "type": "WST"
  },
  "meta": {
    "source": {
      "copyright": "http://www.bom.gov.au/other/copyright.shtml",
      "disclaimer": "http://www.bom.gov.au/other/disclaimer.shtml",
      "office": "QLDRO",
      "region": "Queensland",
      "name": "Australian Government Bureau of Meteorology"
    },
    "issue_datetime_utc": "2026-12-09T09:44:40Z",
    "valid_begin_datetime_utc": "2026-12-09T09:44:33Z",
    "valid_end_datetime_utc": "2026-12-09T10:44:32Z"
  },
  "warning": {
    "id": "IDQ21035",
    "area_state_code": "QLD",
    "issue_type": "Update",
    "onset_datetime_utc": "2026-12-09T09:44:33Z",
    "expires_datetime_utc": "2026-12-09T12:44:33Z",
    "next_issue": "The next warning is due to be issued by 8:45 pm.",
    "title": "<p>Severe Thunderstorm Warning - Southeast Queensland</p> <p>for DAMAGING WINDS, LARGE HAILSTONES and HEAVY RAINFALL</p>",
    "sub_title": "<p>Noosa and parts of Gympie, South Burnett, Sunshine Coast and Somerset Council Areas.</p>\n<p></p>",
    "scope": "Public",
    "phenomena_summary": "<p>for DAMAGING WINDS, LARGE HAILSTONES and HEAVY RAINFALL</p>",
    "info": [
      {
        "phase": "REN",
        "type": "WST",
        "severity_code": "STD",
        "priority": "W",
        "category": "Met",
        "onset_datetime_utc": "2026-12-09T09:44:33Z",
        "end_datetime_utc": "2026-12-09T10:44:32Z",
        "phenomenon_list": [
          "W",
          "LH",
          "R"
        ],
        "index": "1",
        "link_image": "/products/IDQ21047",
        "phenomena": "<p>DAMAGING WINDS, LARGE HAILSTONES and HEAVY RAINFALL</p>",
        "is_hazard": "true",
        "area_summary": "Gympie, Somerset, South Burnett, Sunshine Coast and Noosa",
        "area": [
          {
            "geocode": [
              {
                "type": "aac:metropolitan",
                "code": "QLD_ME004",
                "name": "Greater Brisbane and Surrounds"
              },
              {
                "type": "aac:metropolitan",
                "code": "QLD_ME006",
                "name": "Sunshine Coast",
                "parent_code": "QLD_ME004"
              }
            ]
          }
        ]
      }
    ]
  }
}
```

The details response contains `ref`, `meta` and `warning` objects. The
`warning.info` array contains individual sections of the same warning. Fields
vary by warning type and may be omitted or null. Text fields can contain HTML
fragments or plain text. Additional observed fields include:

- meta: `issue_next_datetime_utc`
- warning: `area_summary`, `issued_at`, `advice`, `advice_contact`,
  `instruction`, `postamble1`, `validity_text`
- warning.info: `summary`, `situation`, `for_text`, `flood_status`,
  `prediction`, `sequence`, `river_site_obs`

Observed warning type codes include `WST` (severe thunderstorm), `WMS`
(marine wind), `WFL` (flood) and `WHW` (heatwave). List severity codes are
arrays, whereas section severity codes are strings. Section `is_hazard` is
represented by the strings `"true"` and `"false"` in the observed responses.
Section phases can vary within one warning, including partial cancellations.
Useful text can also occur in non-hazard sections. Product validity times
and warning expiry times are separate fields.

Flood river observation section sample output (trimmed):

```json
{
  "type": "WFL",
  "is_hazard": "false",
  "area": [
    {
      "geocode": [
        {
          "type": "aac:river_obs_site",
          "code": "QLD_RO0833",
          "name": "Paroo River at Caiwarro"
        }
      ]
    }
  ],
  "river_site_obs": [
    {
      "height_m": "1.40",
      "height_change_tendency": "steady",
      "height_obs_datetime_utc": "2026-12-08T23:00:00Z",
      "lat_dec_deg": -28.683,
      "lon_dec_deg": 144.783,
      "datum": "LGH"
    }
  ]
}
```

River observation heights are strings in the observed response. The associated
observation site is identified by the `aac:river_obs_site` geocode in the
same section.

Warning graphics:

- GET /products/{product_id}

The `warning.info[].link_image` field can contain an API-relative product
path such as `/products/IDQ21047`. The observed product request returned
binary `image/png` content. Multiple sections can reference the same graphic.
The supplied marine, flood and heatwave details samples do not contain image
references. Heatwave graphic discovery remains unverified.

The warning details and graphic routes were observed in browser traffic;
third-party access and usage permissions have not been established.

## Client usage and integration status

The client accepts an existing `aiohttp` session and returns raw API
responses. The active collector resolves canonical place details, fetches
station observations, grid forecasts and coordinate warnings, and maps those
payloads to the structures consumed by the existing entities.

Existing config entries retain their custom entity names and sensor selections.
Configured registry entries retain their entity IDs, including custom IDs,
when the integration reloads; deselected entities are removed after a
successful unload.
In the V2 baseline, entries that only store coordinates are migrated using the
saved location title and a clearly nearest candidate within 10 km. If the
result is ambiguous or too far away, setup asks the user to select a BoM place
in the Configure flow.

The `feature/location-and-station-selection` change replaces that migration
lookup with coordinate search followed by canonical place details. Manual
latitude/longitude input and Home Assistant zone selection use the same
resolution path. Zone coordinates are captured during configuration. Existing
saved coordinates are retained where available, with Home Assistant home
coordinates used as the fallback for new coordinate input. Coordinate and
zone selection proceed to weather and station configuration without another
suburb search. Entries without a place ID can resolve their saved coordinates
at setup; unsuccessful resolution does not silently substitute another place.

The change retains the original coordinates for astronomy and warnings
(subject to the existing warning truncation described above). Grid forecasts
use the canonical place grid within 12 km, or the saved coordinate-specific
grid and timezone beyond 12 km. Forecast text area codes and station candidates
still come from the canonical named place, including for remote locations.

Automatic observation station selection remains the default; users can select
a station ID from the filtered candidates instead. The selected station is
used for observations only, and is not silently replaced if unavailable.
These configuration changes use the existing client and collector and add no
new recurring polling. This describes the supplied feature implementation,
not a confirmation that the change has merged or been released upstream.

For hourly forecasts, the adapter derives day or night from the forecast's
local timezone and that local day's astronomical sunrise and sunset. If those
inputs are unavailable or invalid, `is_night` is `null`; forecast rain fields
are mapped to the flattened values consumed by existing entities.

Daily and hourly forecast responses must contain usable dates and times.
Malformed core forecast responses fail the refresh without replacing the
last-good forecasts. Text, astronomy and three-hourly forecasts are optional:
if one fails, its affected fields are cleared while core data remains
available. Missing or unknown icon codes and incomplete rain ranges are
reported as unavailable rather than guessed. Weather forecasts use Home
Assistant's native low-temperature and wind-gust fields.

A valid empty warnings list means there are no warnings. A malformed warning
response instead makes the warnings sensor unavailable until a valid response
arrives; it does not make otherwise successful core data unavailable.
Supported warning types, issue and expiry times, and cancellation or final
phases are mapped to the legacy fields.

Some differences remain. The newer daily forecast does not expose the legacy
sliding “now” labels and temperatures; the adapter uses the daily maximum and
overnight minimum as approximate replacements. Fire-danger values are mapped
when the requested forecast text payload contains them, but the new API's
regional coverage and color metadata may differ. Warning coordinates are
truncated to hundredths before lookup, so behavior near warning boundaries is
not guaranteed to match legacy geohash results. Tidal forecasts and historical
observations are available from the API but are not features of this
integration.

These APIs are undocumented and may change without notice. Tests validate
requests, payload mapping and collector integration with mocked responses; live
BoM service behavior is not guaranteed by those tests.

## Retired legacy geohash API

The integration no longer calls these endpoints; they are not used as a
fallback from the new API.

Legacy endpoint family:

- https://api.weather.bom.gov.au/v1/locations/{geohash}
- .../observations
- .../forecasts/daily
- .../forecasts/hourly
- .../warnings

Legacy location-search sample (Darwin City):

```json
{
  "data": [
    {
      "geohash": "qvv117j",
      "id": "Darwin City-qvv117j",
      "name": "Darwin City",
      "state": "NT"
    }
  ]
}
```
