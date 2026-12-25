# Bureau of Meteorology Custom Component

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://github.com/hacs/integration)
![GitHub Release](https://img.shields.io/github/v/release/bremor/bureau_of_meteorology?style=for-the-badge)
![GitHub License](https://img.shields.io/github/license/bremor/bureau_of_meteorology?style=for-the-badge)
![Maintenance](https://img.shields.io/maintenance/yes/2026?style=for-the-badge)

This Home Assistant custom component uses Australia's [Bureau of Meteorology (BOM)](http://www.bom.gov.au) as a source for weather information.

**NOTE:** This integration only supports locations within Australia.

## Installation

This component can be installed via the Home Assistant Marketplace, or manually.

### Marketplace

If you are running Home Assistant version 2026.11 or newer, use the [Marketplace](https://www.home-assistant.io/integrations/marketplace/) in Home Assistant's "Settings" to search for 'bureau_of_meteorology' and install it.

If your Home Assistant is older than version 2026.11, you can install the component via the Marketplace's predecessor, [HACS](https://hacs.xyz/) (Home Assistant Community Store). If you do not have HACS installed, it will be necessary to install it first.

### Manual Installation

Download the [latest stable release](https://github.com/bremor/bureau_of_meteorology/releases/latest) in either 'zip' or 'tar.gz' format, extract the archive, and copy the files in a new 'custom_components/bureau_of_meteorology' directory in your Home Assistant installation.

## Configuration

After installation (which puts the files in place), the integration needs to be added to your Home Assistant instance to make it active, and then configured for your needs.

### Assisted

This link will open your Home Assistant instance (if you are on the same network) and begin the process of setting up the Bureau of Meteorology integration.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=bureau_of_meteorology)

### Manual

After you have installed the custom component (see above):

1. Goto the `Configuration` -> `Integrations` page.
2. On the bottom right of the page, click on the `+ Add Integration` sign to add an integration.
3. Search for `Bureau of Meteorology`. (If you don't see it, try refreshing your browser page to reload the cache.)
4. Click `Submit` to add the integration.

To update an existing location or its sensors, open the integration and click
`Configure`. Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

### Upgrading from v1 to v2

Create a full Home Assistant backup before upgrading. Keep the existing
integration entry; Home Assistant migrates its configuration entry when the v2
integration loads. The migration preserves existing entry data and maps the
legacy forecast entity name to the v2 weather entity name. After upgrading,
open `Configure` and verify the saved location, station, forecast and sensor
choices.

The config-entry migration is forward-only. Do not roll back by installing the
v1 integration files over a migrated entry. To return to v1, restore a full
Home Assistant backup made before the upgrade so both the integration files
and configuration-entry storage are restored together.

### Combined weather entity and hourly entity deprecation

The main weather entity now provides both daily and hourly forecasts. New
locations create only this entity. Existing daily entity IDs and unique IDs
are preserved, and existing registered hourly entities continue to work during
the transition, including entities with customised IDs. Individual forecast
sensors are unchanged.

Affected locations receive a notice in **Settings → System → Repairs** with
the actual entity IDs. Update dashboards, custom cards, automations, scripts,
templates and external integrations to reference the combined weather entity.
For hourly forecasts, select the hourly forecast type on the card or use the
`weather.get_forecasts` action with `type: hourly`. Enable the replacement
entity if it was previously disabled. For example (substitute your own entity ID):

```yaml
action: weather.get_forecasts
target:
  entity_id: weather.brisbane
data:
  type: hourly
response_variable: bom_forecast
```

The legacy hourly weather entity is deprecated, not removed in this release.
Removal will be considered no earlier than six calendar months after the first
stable release containing both the consolidated entity and the Repairs notice,
and only after reviewing outstanding compatibility issues. See the release
notes for the eventual removal schedule. No automatic rewriting of user
configurations is performed.

## Troubleshooting

Please set your logging for the custom_component to debug:

```yaml
logger:
  default: warn
  logs:
    custom_components.bureau_of_meteorology: debug
```

Reload Home Assistant.

Go to Settings → System → Logs, select the 'Home Assistant Core' log provider, and either open 'Filters' and select the 'Bureau of Meteorology' integration or enter 'custom_components.bureau_of_meteorology' (without the quotes) in the search box to check the logs for messages from the custom component.

Observation rejection logs include the reason and observation age where available,
without the full API response. Logs may contain place and station identifiers;
review and redact them before sharing.

## Notes

1. This integration will not refresh data faster than once every 5 minutes.
2. All feature requests, issues and questions are welcome via the project repository on GitHub.

## Release Notes

See the project's [Releases](https://github.com/bremor/bureau_of_meteorology/releases) page on GitHub for release notes of each version.
