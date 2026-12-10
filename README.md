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

1. Go to the `Configuration` -> `Integrations` page.
2. On the bottom right of the page, click on the `+ Add Integration` sign to add an integration.
3. Search for `Bureau of Meteorology`. (If you don't see it, try refreshing your browser page to reload the cache.)
4. Select your preferred location method:
   - **Place or suburb** – Search for a BoM location.
   - **Latitude and longitude** – Enter your location coordinates.
   - **Home Assistant zone** – Select a zone, such as `zone.home`.
5. Enter a name for your weather entity and select your preferred observation station. Leave **Automatic (BoM nearest station)** selected if you do not have a preference.
6. Select the sensors you would like to create and complete the configuration.

Latitude/longitude and Home Assistant zone selections automatically resolve to a BoM location.

Selecting an alternative observation station only changes where current observations are sourced from. Forecasts and warnings remain based on your selected location. Automatic selection uses the nearest station returned by BoM’s existing station filters for the canonical named place; it does not continually search for a closer or available station. Displayed station distances are measured from that named place, not necessarily from your entered coordinates.

To update an existing location, observation station or its sensors, open the integration and click `Configure`. Select **Keep existing location** to retain your current location, or select an alternative location method. Existing configuration settings and entity names are retained, without needing to remove and re-add the integration.

Latitude and longitude are prepopulated using your existing saved coordinates where available, otherwise Home Assistant's home coordinates are used.

If you change the location of a Home Assistant zone after configuration, you will need to configure the integration again.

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
