# Bureau of Meteorology Custom Component

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://github.com/custom-components/hacs)
![GitHub Release](https://img.shields.io/github/v/release/bremor/bureau_of_meteorology?style=for-the-badge)
![GitHub License](https://img.shields.io/github/license/bremor/bureau_of_meteorology?style=for-the-badge)
![Maintenance](https://img.shields.io/maintenance/yes/2026?style=for-the-badge)

## **This integration only supports locations within Australia.**

This Home Assistant custom component uses the [Bureau of Meteorology (BOM)](http://www.bom.gov.au) as a source for weather information.

## Installation (There are two methods, with HACS or manual)

Install via HACS (default store) or install manually by copying the files in a new 'custom_components/bureau_of_meteorology' directory.

## Configuration

After you have installed the custom component (see above):

1. Goto the `Configuration` -> `Integrations` page.
2. On the bottom right of the page, click on the `+ Add Integration` sign to add an integration.
3. Search for `Bureau of Meteorology`. (If you don't see it, try refreshing your browser page to reload the cache.)
4. Click `Submit` so add the integration.

To update an existing location or its sensors, open the integration and click
`Configure`. Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

Location selection supports a named BoM place, manual latitude/longitude or a
Home Assistant zone. In Configure, **Keep existing location** retains the
saved place and coordinates without a fresh autocomplete search. Manual
coordinates default to existing saved values, or Home Assistant's home
coordinates if no saved pair exists. Zone coordinates are saved at configuration
time; configure again if the zone moves.

Coordinates and zones are automatically resolved by BoM during configuration,
then proceed directly to weather and observation station selection. No suburb
search is required. Following BoM's website, locations within 12 km of a named
place use its forecast grid; more remote locations use the returned coordinate
grid and timezone. Text forecasts and station candidates come from the resolved
named place. Astronomy uses the saved coordinates; warnings retain the API
client's existing two-decimal truncation.

When choosing the weather entity name, select an observation station or leave
**Automatic (BoM nearest station)** selected. The list contains the stations
returned by BoM for the selected forecast place, with station IDs and distances
from that place when available. This changes current observations only;
forecast and warning locations remain unchanged. A manually selected station
is not silently replaced if observations become unavailable. Existing entity
names are retained when changing the station through Configure. Selecting a
different BoM place defaults the station to automatic.

## Troubleshooting

Please set your logging for the custom_component to debug:

```yaml
logger:
  default: warn
  logs:
    custom_components.bureau_of_meteorology: debug
```

### Notes

1. This integration will not refresh data faster than once every 5 minutes.
2. All feature requests, issues and questions are welcome.

## Release Notes

See [Releases](releases)
