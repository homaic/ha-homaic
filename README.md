# Homaic for Home Assistant

Send your Home Assistant's devices to your [Homaic](https://homaic.io) house. Each one arrives with its room and floor, in a list you look over before anything is brought in.

## Install

1. In Home Assistant: Settings, Marketplace, Add from link, then `homaic/ha-homaic`.
   Add from link needs a GitHub account connected in Home Assistant first. If none is connected, Home Assistant asks you to connect one when you select Add.
   On a Home Assistant older than 2026.11, use HACS: Custom repositories, `homaic/ha-homaic`, type Integration.
2. Install Homaic, then restart Home Assistant.
3. Save your house in Homaic before you add the integration.
4. In Home Assistant: Settings, Devices & services, Add integration, Homaic.
5. Choose **homaic.io** or **Homaic Local** (and enter your Homaic Local address, such as `http://homeassistant.local:3000`), then sign in with Homaic.

The first send happens on its own. After that, press **Send devices to Homaic**, or call `homaic.send_devices`.

## What is sent

For each device: Home Assistant's own number for it, its name, the name you gave it, maker, model, model id, serial number, software and hardware versions, its area, the device it connects through, which integrations it belongs to, and whether Home Assistant lists it as a service or as turned off. For each device, the types of its main entities (light, lock, sensor and so on). For each area: Home Assistant's own number for it, its name and its floor. For each floor: its number, name and level. For each integration a device belongs to: Home Assistant's number for it and its kind, such as `zha` or `hue`. And the version of Home Assistant.

Never sent: entity ids or names, any other state, MAC addresses or other connections, the identifiers each integration gives a device, configuration URLs, integration titles, or any token or password.

Homaic takes up to 2,000 devices in one send.

When a battery runs low (15% or under) or a filter is due (10% of its life or under), Home Assistant tells Homaic, so the job is written down on that thing: the device's own number, which of the two it is, the percent, and when. It tells Homaic again when the reading is back, and the job closes. Water leaks, smoke, carbon monoxide, gas, doors, locks and motion are never sent.

Home Assistant has no filter type, so a sensor with no type is read as a filter by what its integration calls it, or else by its own name. An on/off sensor known only by its name counts when the name says just that a filter needs replacing or cleaning, such as "Replace filter" or "Filter dirty", or when it is marked as a problem and named only "Filter". "Filter closet smoke" and "Furnace filter door" do not count. A percent known only by its name counts when the name says just that it is a filter's life, such as "Filter life" or "HEPA filter remaining". "Filter closet gas" does not count. A sensor that says a filter is installed or switched on is never sent.

## Sign out

Remove the integration in Home Assistant, and disconnect Home Assistant in Homaic under Settings, AI.

## License

Apache-2.0
