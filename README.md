# Bureau of Meteorology Custom Component

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://github.com/custom-components/hacs)
![GitHub Release](https://img.shields.io/github/v/release/bremor/bureau_of_meteorology?style=for-the-badge)
![GitHub License](https://img.shields.io/github/license/bremor/bureau_of_meteorology?style=for-the-badge)
![Maintenance](https://img.shields.io/maintenance/yes/2026?style=for-the-badge)

## **This integration only supports locations within Australia.**

This Home Assistant custom component uses the [Bureau of Meteorology (BOM)](http://www.bom.gov.au) as a source for weather information.

## Installation (There are two methods, with HACS or manual)

In HACS, search for **Bureau of Meteorology** and download the integration.
For a manual installation, copy the complete
[`custom_components/bureau_of_meteorology`](custom_components/bureau_of_meteorology)
folder into the `custom_components` directory alongside your Home Assistant
`configuration.yaml`. Restart Home Assistant after either installation method.

## Configuration

1. Go to **Settings → Devices & services → Add integration**.
2. Search for **Bureau of Meteorology**.
3. Check the latitude and longitude for the Australian location you want forecasts for.
   The form starts with your Home Assistant coordinates.
4. Choose a name and select the observations, forecasts and warnings you want to enable.

To update an existing location or its sensors, open the integration and click
`Configure`. Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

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
