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

Download and extract the [latest stable release](https://github.com/bremor/bureau_of_meteorology/releases/latest).
If there is no `custom_components` directory alongside your Home Assistant
`configuration.yaml`, create one.
Copy the entire [`bureau_of_meteorology`](custom_components/bureau_of_meteorology)
folder from the archive's `custom_components` directory into that directory.
Restart Home Assistant.

## Configuration

After installation (which puts the files in place), the integration needs to be added to your Home Assistant instance to make it active, and then configured for your needs.

### Assisted

This link will open your Home Assistant instance (if you are on the same network) and begin the process of setting up the Bureau of Meteorology integration.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=bureau_of_meteorology)

### Manual

1. Go to **Settings → Devices & services → Add integration**.
2. Search for **Bureau of Meteorology** and select it.
3. Choose an Australian location. Search for a place or suburb, enter coordinates
   (initially set to your Home Assistant location), or select a Home Assistant zone.
4. Name the weather entity and choose an observation station. Leave the station
   on **Automatic** to use the station selected by BoM.
5. Choose which observation, forecast and warning sensors to create and follow
   the prompts for the sensor groups you enable.

To update an existing location or its sensors, open the integration and click
`Configure`. Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

### Active warnings

When warning sensors are enabled, the integration also creates
`binary_sensor.<warnings_basename>_active_warnings`. It is on when at least one
returned warning is neither expired nor conclusively cancelled, off when the
valid snapshot contains no active warnings, and unavailable when the warning
refresh is unsuccessful. The existing warnings count sensor is unchanged. You can
disable the binary sensor in the entity registry.

Activity is evaluated on coordinator refreshes. Final, partially cancelled,
unknown-severity and future-onset warnings may remain active. The sensor does
not establish whether a hazard affects your exact location. **Do not use this
integration as a primary emergency warning or life-safety system.** Refer to
official BOM warnings and emergency services; unavailable is not an all-clear.

### Synthetic-CAP alerts

When creating or configuring a location with warnings enabled, select
**Enable Synthetic-CAP alerts** on the warnings sensor configuration screen.
This is optional (off by default) and works without Warning Enrichment or
Warning Image Caching. It creates `sensor.<warnings_basename>_synthetic_cap_alerts`
and adds flat presentation attributes to the existing active warnings binary
sensor. It makes no additional BOM API requests. Enable Warning Enrichment for
detailed warning descriptions, including the selected alert's description on
the binary sensor for compatible dashboard tooltips.

**Synthetic-CAP is locally generated, not official BOM CAP XML distributed
via FTP.** It is not CAP-conformant and must not be used as a primary emergency
warning system. See [Synthetic-CAP alerts](docs/SYNTHETIC-CAP.md) for the data
contract, mapping limitations, and dashboard configuration.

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

Maintenance notices are separate from BoM weather warnings. Future releases
may publish integration-wide notices about upcoming changes or known issues
that require attention via Repairs. Notices are generated locally by the
installed integration; there is no remote announcement feed.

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
