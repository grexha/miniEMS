---
revision_date: 2026-12-31
---

# Heat Pump Watch

Once a day the watch checks whether the heat pump ran normally on the previous day, and only speaks up if something is wrong. Once a week it compares the efficiency at the same outdoor temperature.

It **only reads**: it changes nothing on the heat pump and is independent of the hot-water and heating control. It is off by default.

## Setup

1. Open *System → Settings → Heat Pump Watch* and check the sensors. For a Lambda heat pump they are [pre-filled](#defaults-for-lambda-heat-pumps), otherwise enter yours. The two required ones are enough to start with.
2. Save. This restarts the add-on.
3. At the top of the same page, under *Control Mode*, switch on *Heat pump watch*. It takes effect immediately, without saving or restarting (since v4.6.0).
4. Under *Devices → Heat Pump Watch* click the button that checks yesterday right away. If the data is reported as incomplete, outdoor temperature or flow setpoint is missing for more than four hours of the day.

### Which sensors?

**Required:** if either is missing, the watch checks nothing.

| Sensor | Field | Unit | Used for |
|---|---|---|---|
| Outdoor temperature | `hp_watch_ambient_entity` | °C | Heating pause, data completeness, weekly evaluation |
| Flow setpoint of the heating circuit | `hp_watch_flow_setpoint_entity` | °C | Heating pause, jumps, data completeness |

**Optional for the daily check:** without one, only what the last column says is lost.

| Sensor | Field | Unit | Without it |
|---|---|---|---|
| Flow offset | `hp_watch_offset_entity` | K | Changes are not listed. A manual change may be reported as a jump (R2) |
| Room setpoint | `hp_watch_room_setpoint_entity` | °C | Same as for the offset |
| Energy manager state | `hp_watch_energy_manager_entity` | – | Changes of the energy manager are not listed |
| Room sensors | `hp_watch_rooms` | °C | No check for cold rooms (R4) |
| Compressor starts | `hp_watch_starts_entity` | counter | No check for many starts (R3), no starts in the weekly evaluation |
| Heating rod runtime | `hp_watch_heating_rod_entity` | h, counter | No report when the heating rod ran (R7) |

**For the weekly evaluation and excess consumption (R8):** R8 only needs the outdoor temperature and the electricity of the whole heat pump; the electricity for hot water is recommended. The weekly evaluation only runs if, besides the outdoor temperature, **all three** required counters are set.

| Counter | Field | Unit | Needed? |
|---|---|---|---|
| Heat produced by the compressor | `hp_watch_thermal_entity` | Wh or kWh | **required** |
| Electricity of the whole heat pump | `hp_watch_power_entity` | kWh | **required** |
| Heating runtime | `hp_watch_heating_runtime_entity` | h | **required** |
| Hot-water runtime | `hp_watch_hw_runtime_entity` | h | recommended: keeps hot-water hours out of the comparison by outdoor temperature |
| Defrost runtime | `hp_watch_defrost_runtime_entity` | h | recommended: keeps defrost hours out of that comparison |
| Electricity for hot water | `hp_watch_hw_power_entity` | kWh | recommended: without it, the heating electricity includes hot water |
| Heat for hot water | `hp_watch_hw_thermal_entity` | kWh | optional: performance factor of hot water, only together with its electricity |
| Number of defrosts | `hp_watch_defrosts_entity` | counter | optional: defrosts per week |
| PV yield | `hp_watch_pv_entity` | kWh | optional: PV yield per day for context |

### Defaults for Lambda heat pumps

Since v4.4.1 the fields are pre-filled with the sensors of the `lambda_heat_pumps` integration:

| Field | Default |
|---|---|
| `hp_watch_ambient_entity` | `sensor.eu08l_ambient_temperature` |
| `hp_watch_flow_setpoint_entity` | `sensor.eu08l_hc1_target_temp_flow_line` |
| `hp_watch_offset_entity` | `sensor.eu08l_hc1_set_flow_line_offset_temperature` |
| `hp_watch_room_setpoint_entity` | `sensor.eu08l_hc1_target_room_temperature` |
| `hp_watch_energy_manager_entity` | `sensor.eu08l_emgr_operating_state` |
| `hp_watch_starts_entity` | `sensor.eu08l_hp1_compressor_start_cycling_total` |
| `hp_watch_heating_rod_entity` | `sensor.eu08l_hp1_heating_rod_runtime_total` |
| `hp_watch_thermal_entity` | `sensor.eu08l_hp1_compressor_thermal_energy_output_accumulated` |
| `hp_watch_hw_thermal_entity` | `sensor.eu08l_hp1_hot_water_thermal_energy_total` |
| `hp_watch_hw_power_entity` | `sensor.eu08l_hp1_hot_water_energy_total` |
| `hp_watch_heating_runtime_entity` | `sensor.eu08l_hp1_heating_runtime_total` |
| `hp_watch_hw_runtime_entity` | `sensor.eu08l_hp1_hot_water_runtime_total` |
| `hp_watch_defrost_runtime_entity` | `sensor.eu08l_hp1_defrost_runtime_total` |
| `hp_watch_defrosts_entity` | `sensor.eu08l_hp1_defrost_cycling_total` |

You have to check or enter these yourself:

- **Electricity of the whole heat pump** (`hp_watch_power_entity`) is empty. The integration only knows the consumption of the compressor. Enter the kWh counter of your electricity meter, otherwise there is no weekly evaluation. It should be the same meter that the integration uses for hot water, otherwise the values do not match.
- **Another name:** `eu08l` is the name suggested when setting up the integration. If you chose another one, your sensors have other names.
- **Sensors you do not have:** clear the field, otherwise the watch reports the sensor as dead (R5). The runtime sensors only exist in newer versions of the integration, and `ambient_temperature` not with every firmware of the heat pump.
- **Several heat pumps or heating circuits:** only the first heat pump (`hp1`) and the first heating circuit (`hc1`) are pre-filled.

When updating from v4.4.0, empty fields are only filled while the watch is off.

### What to look for in a sensor

The watch reads Home Assistant's long-term statistics. Therefore:

- **Only enter `sensor` entities with statistics.** `number` and `climate` entities have none. For offset and room setpoint, use the sensor that shows the heat pump's value. *Developer tools → Statistics* shows whether a sensor has statistics.
- **Exception, energy manager:** the normal history is enough. `sensor`, `select`, `switch` and `binary_sensor` all work.
- **Counters that never stop counting:** for heat, electricity, runtimes, starts and defrosts, use the lifetime counter, not the daily value.
- **Outdoor temperature:** use the measured value, not a damped or calculated one.

Every sensor entered, except the energy manager, is also checked for being missing or unavailable for more than an hour (R5).

**Rooms** are a list of `Name:sensor:wanted temperature`, separated by commas:

```
Living room:sensor.example_living_room:21, Bath:sensor.example_bath:22.5, Hall:sensor.example_hall
```

Use a decimal point; 5 to 35 °C is allowed. Without a temperature, the watch only checks that the sensor still delivers values.

### Other settings

All of them have a default and can stay as they are.

| Setting | Default | Meaning |
|---|---|---|
| `hp_watch_enabled` | off | Switch the watch on. Switch at the top under *Control Mode*, takes effect immediately |
| `hp_watch_time` | `06:30` | Time of the daily check, 00:20 at the earliest |
| `hp_watch_pause_setpoint_c` | `20` °C | Below this flow setpoint, heating counts as paused (R1) |
| `hp_watch_pause_min_h` | `4` h | A heating pause is reported from this length (R1) |
| `heating_limit_temp_c` | `15` °C | Heating limit (R1), in the section *Load Forecast & Bridging Plan* |
| `hp_watch_jump_k` | `3` K | A change this large within an hour counts as a jump (R2) |
| `hp_watch_max_starts` | `6` | More starts per day are reported (R3) |
| `hp_watch_room_delta_k` | `1` K | How far a room may be below its wanted temperature (R4) |
| `hp_watch_excess_pct` | `20` % | How far the heating electricity may be above the usual (R8) |
| `hp_watch_ref_start`, `hp_watch_ref_end` | empty | Reference period for the weekly evaluation and R8 (`YYYY-MM-DD`), at most 200 days |
| `hp_watch_notify_enabled` | on | Send urgent findings to the phone |
| `hp_watch_ntfy_server` | `https://ntfy.sh` | ntfy server |
| `hp_watch_ntfy_topic` | empty | ntfy topic. Empty = no push |

## What is checked daily

| No. | Check | Reported when | Push |
|---|---|---|---|
| R1 | Heating pause | Flow setpoint below 20 °C although it is colder outside than the heating limit, from 4 hours. Interruptions of up to 3 hours count as one pause | yes |
| R2 | Jump in the flow setpoint | At least 3 K within an hour without a change of offset or room setpoint | – |
| R3 | Many starts | More than 6 compressor starts per day | – |
| R4 | Room too cold | On average more than 1 K below the wanted temperature on 2 days in a row | yes |
| R5 | Sensor dead | Not available for more than an hour. For outdoor temperature, flow setpoint and rooms also: no values for 24 hours | yes |
| R6 | Setting changed | Offset, room setpoint or energy manager: only appears in the list of changes | – |
| R7 | Heating rod ran | Runtime above 0 | yes |
| R8 | More electricity than usual | On 2 days in a row more than 20 % above the heating electricity that is usual at this outdoor temperature | yes |

If a day has less than 20 hours of data, the watch only checks the sensors and marks the data as incomplete.

**What "usual" means for R8:** the watch fits a straight line through heating electricity and outdoor temperature of the days in the reference period. If none is set, or it has fewer than 10 usable days, the 28 days before are used.

- The excess must also be larger than 1.5 times the usual scatter. If the consumption varies a lot, the report comes later.
- Not judged are days above the heating limit, days with gaps in the data, and days more than 2 K colder or warmer than all days compared with.
- Without a reference period, the watch gets used to a permanently higher consumption after some weeks.
- R8 does not notice small changes, for example a few kelvin more flow temperature in single hours.

The page shows the comparison for the last day even if nothing is unusual.

Every finding is reported **once**. A room that stays cold, lasting excess consumption or a dead sensor is reported again only after it was fine in between.

## Where the results are

- **Page *Devices → Heat Pump Watch*:** last check, weekly evaluation, earlier findings, changed settings.
- **Log:** every new finding and every changed setting.
- **Home Assistant:** `sensor.miniems_heat_pump_watch` shows the number of findings, its attribute `findings` the texts.
- **Phone:** urgent findings (column Push) via [ntfy](https://ntfy.sh). Enter the topic under *ntfy topic* and subscribe to it in the ntfy app. The page has a button for a test push.

!!! warning "The ntfy topic is like a password"
    Anyone who knows it can read along. The messages contain room names and temperatures and pass through the server entered. Without a topic nothing is sent.

## Weekly evaluation

The last full week from Monday to Sunday is evaluated.

- **Performance factor** = heat / electricity.
- **By outdoor temperature:** only hours of continuous heating, without hot water and defrosting, in steps of 3 K. A row appears from 5 hours on.
- **Comparison:** with a *Reference period*, the values at the same outdoor temperature are shown next to it. A period in which no settings were changed is a good choice.
- **Heating electricity per day** with outdoor temperature and PV yield. The PV yield indicates how much the sun helped to heat the house.

Single weeks vary with sun, airing and wind. Only a deviation that lasts for several weeks means something.

## Before and after

Did a change make a difference? On the page under *Before and after*, choose the day of the change, or click *Compare* in the list *Changed settings*. The watch compares the days before with the days after, 14 each by default, 3 to 60 are possible. The day of the change does not count. This also works for changes no sensor knows about, for example to the heating curve or a radiator.

Everything is compared at the **same outdoor temperature**:

| Row | Meaning |
|---|---|
| Efficiency (SPF) | only hours of continuous heating |
| Heating electricity and heat per day | "Before" is what the days before would lead you to expect in this weather |
| Flow setpoint | actual mean without heating pauses. If the heat pump follows the room temperature, it often changes less than the offset |
| Rooms | mean temperature of each room entered |

- **"May be chance":** the difference is smaller than the variation that occurs without any change. More days make the result more precise. Sun, guests and airing are not compensated.
- **Small steps:** 1 K less flow temperature saves only a few percent of electricity. After 14 days this usually disappears in the variation; 30 days and more are more likely to show it.
- **Other changes** in the same period are named as far as a sensor shows them. The effect can then not be attributed to one change.

Which rows appear depends on the sensors entered. The comparison is not stored and changes nothing.

## Looking back

Since v4.5.0 the watch can also check a past period: on the page *Devices → Heat pump watch* under *Looking back*, choose From and To and click *Check period*. At most 200 days are possible, ending yesterday at the latest. Depending on the period and the computer this takes a while, and it can be cancelled.

- **Checked are** heating pauses (R1), jumps (R2), starts (R3), cold rooms (R4), the heating rod (R7) and excess consumption (R8), with today's limits and wanted temperatures. Dead sensors (R5) and changed settings (R6) are not included.
- **Days with data:** the table shows for each check on how many days there was data. A dash means not checked, not "all fine".
- **Missing weeks** are added to the weekly evaluation if there are statistics for heat and electricity. 60 weeks are kept. The breakdown by outdoor temperature only exists from the day the runtime counter has statistics.
- **No side effects:** no push, no log entries, the sensor in Home Assistant stays the same. Cancelling changes nothing. Only the latest result is stored.
