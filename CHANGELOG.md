# Changelog

## Unreleased

- Choose **homaic.io** or your own **Homaic Local** address when adding Homaic. Devices, low batteries and filters go to the one you chose. Homes already connected to homaic.io keep sending with no step.
- Reloading Homaic no longer logs the error "Unable to remove unknown job listener".

## 0.3.5

- A sensor that says a filter is installed or switched on, such as aerosmart's "Fine dust filter installed" or Electrolux's "Charcoal filter", is no longer sent as a filter due. Their replace-filter sensors still are.
- A percent with no type, whose own name you typed in ESPHome or MQTT, such as Filter closet gas or Filter closet smoke level, is no longer sent as a filter's life. Without a key from its integration, a percent counts only when its name says just that it is a filter's life, such as Filter life or HEPA filter remaining.
- A Tuya Qingfeng air purifier counts filter use, not life left. Its filter is now sent as due when it is worn out, no longer when it is new. Other Tuya purifiers are read as before.
- Home Assistant 2026.9 and later no longer log warnings that ask you to report Homaic. The same fields are sent.
- In Home Assistant's Marketplace, Homaic is listed under Productivity & information and can be found with the Cloud filter.

## 0.3.4

- An on/off sensor with no type, whose own name you typed in ESPHome or MQTT, such as Filter closet smoke or Furnace filter door, is no longer sent as a filter due. Without a key from its integration, such a sensor counts only when its name says just that a filter needs replacing or cleaning, such as Replace filter or Filter dirty.

## 0.3.3

- A fault or a percent on a device with "filter" in its name, such as a smart plug called Pool filter pump, is no longer sent as a filter due. A filter counts when its integration calls it a filter, whatever the device or the entity id is called.
- A DROP water filter's cartridges are sent when due, whatever the device is called.

## 0.3.2

- A Samsung water filter or range hood filter from SmartThings is sent as due when it is worn out (90% used or more), no longer when it is new.
- A water leak sensor with "filter" in its name, such as one under a water filter, no longer sends its leak or a fault as a filter due. Water filters with their own leak sensor still send theirs.

## 0.3.1

- A fault on a smoke, carbon monoxide, gas or heat alarm is no longer sent as a filter due when the alarm's name has "filter" in it. Its low battery still becomes a job.

## 0.3.0

- A water leak is no longer sent. Home Assistant stays the leak alarm, as it is for smoke and carbon monoxide. A battery low or a filter due still becomes a job, and the job closes itself when the reading is back.

## 0.2.1

- Stays signed in to Homaic in a quiet house: the sign-in is renewed once a day. Homaic ends a Home Assistant connection only after 30 days unused, or on Disconnect.

## 0.2.0

- A battery low, a filter due, or water found becomes a job on that thing in Homaic. Home Assistant sends the device's number, which of the three, the percent and when; nothing else.

## 0.1.0

- Sign in with Homaic.
- Send devices to Homaic: a button and the `homaic.send_devices` action. The first send happens on its own.
