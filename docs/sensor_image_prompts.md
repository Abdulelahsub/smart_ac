# HVAC Sensor Image Edit Prompts

The files `room-sensors-v2.png`, `indoor-sensors-v2.png`, and
`outdoor-sensors-v2.png` were produced with the built-in image editing mode.
The original scene images remain unchanged. The exact prompt chain used for
each final asset is recorded below.

## Version 3 cleanup edits

The application now loads `room-sensors-v3.png`, `indoor-sensors-v3.png`, and
`outdoor-sensors-v3.png`. These are non-destructive derivatives of the v2
files; all labels, live values, leaders, arrows, and status LEDs are still
rendered by Tkinter so they remain real-time.

### Room v3

Source: `room-sensors-v2.png`

```text
Keep the supplied HVAC room scene unchanged except for the occupancy sensor.
Remove the wall-mounted PIR below the AC and reconstruct the wall cleanly.
Add a small realistic factory-integrated PIR lens centered in the upper fascia
of the indoor split-AC unit. Match the perspective, material, lighting and
scale. Do not add text, callouts, arrows, boxes, numbers, UI or watermarks.
```

### Indoor v3

Source: `indoor-sensors-v2.png`

```text
Keep the supplied indoor-unit cutaway unchanged except for two precise cleanup
operations. Remove the large black digital display module from the electronics
area and replace it with a realistic plain gray control cover and naturally
routed wiring. Remove the visible cylindrical drain-float body and its loose
wire from the lower louver/drain-pan area, leaving a clean hidden drain channel.
Preserve the return-air temperature/humidity sensor, outlet-air temperature
sensor, CT, coil, filters, blower, piping, casing, perspective and lighting.
Do not add text, callouts, arrows, boxes, numbers, UI or watermarks.
```

### Outdoor v3

Source: `outdoor-sensors-v2.png`

```text
Keep the supplied outdoor condenser cutaway unchanged except for sensor
cleanup. Remove the small white ambient sensor from the left coil edge and
reconstruct the coil cleanly. Make the suction pressure transducer and suction
temperature clamp on the insulated low-side line clearly separate pieces of
hardware: a compact service-port pressure transducer above and a distinct
clamp thermistor lower on the line, each with a short realistic wire. Preserve
all other equipment, camera, lighting and proportions. Do not add text,
callouts, arrows, boxes, numbers, UI or watermarks.
```

### Indoor v4 — restored hardware screen

Edit target: `indoor-sensors-v3.png`  
Hardware reference: `indoor-sensors-v2.png`

```text
Use case: precise-object-edit
Restore only the realistic black digital screen/display hardware from the
reference into the edit target at the same lower-right electronics position,
proportions, bezel, perspective, mounting, and wiring. Keep the glass blank
black/off with no baked digits, snowflake, words, status message, LED, icons,
or UI because the application draws those values live.

Preserve the edit target everywhere else, especially the dual return-air
temperature/humidity sensor, CT, supply-air sensor, clean hidden drain channel
with no visible drain float, filters, coil, blower, pipes, PCB, casing,
background, camera and lighting. Do not restore the drain float or add any
summary bar, external box, callout, arrow, label, text, number, or watermark.
```

## Room

### Base edit

```text
Use case: precise object insertion into an existing HVAC simulator scene.

Edit ONLY the supplied room scene image. Preserve the exact composition, aspect ratio, camera, wall, split AC, copper pipes, door, door contact, remote control, wall temperature/humidity display, window, window contact, floor, outdoor condenser, lighting, colors, and all existing objects.

Add one compact realistic white wall-mounted PIR occupancy sensor to the empty wall area above and slightly right of the remote control, approximately at 46% of image width and 31% of image height. The PIR should be clearly recognizable at normal viewing size, professionally installed, correctly scaled and aligned to the wall perspective, with a small translucent faceted lens and a tiny subtle green status LED. It must not cover the AC, remote, thermostat, door, or window.

Do not add any words, numbers, labels, callout boxes, arrows, leader lines, UI panels, icons, watermarks, or decorative elements. Do not alter any display digits already present. The result must look like the same original engineering scene with only the physical occupancy sensor added.
```

### Position correction

```text
Use case: precise corrective object edit.

Keep the supplied edited room scene pixel-composition as unchanged as possible.

1. Remove the white PIR occupancy sensor currently located high on the wall above the door, around x=465, y=210 in this 1677 x 938 image. Reconstruct the plain white wall and its natural shadow/lighting seamlessly there.
2. Reinsert that same compact realistic white PIR occupancy sensor in the clear white wall gap centered around x=745, y=300 (about 44.4% width and 32% height): directly below the split AC unit, directly above the handheld remote controller, and left of the square temperature/humidity display. It must not overlap any object. Keep it small, clearly visible, front-facing on the wall, with translucent faceted lens and a tiny subtle green status LED.

Preserve everything else exactly: AC, pipes, door and contact, remote, temperature/humidity display, window and contact, condenser, floor, lighting, colors, and all digits. Do not add text, numbers, callouts, leader lines, panels, arrows, icons, or watermarks.
```

## Indoor unit

### Cleanup and hardware pass

```text
Use case: precision cleanup and sensor-hardware completion for an HVAC simulator image.

Edit ONLY the supplied cutaway indoor split-air-conditioner image. Preserve the exact unit, filters, blue evaporator coil, cross-flow fan, copper pipes, circuit board, wiring, black display module, casing, camera, aspect ratio, lighting, colors, and white background.

Remove ONLY the three baked annotation callouts and their graphics:
- the "Inlet Air Temp" text box, blue leader line, and blue endpoint circle at upper left;
- the "CT" text box, green leader line, and green endpoint circle at upper right;
- the "Outlet Air Temp" text box, orange leader line, and orange endpoint circle at bottom center.
Seamlessly reconstruct the white background behind the removed callouts and lines. Keep the physical inlet sensor probe at about x=242,y=235, the physical CT around x=1425,y=313, and the physical outlet sensor probe around x=790,y=739.

Upgrade the existing inlet sensor into a compact realistic dual temperature-and-humidity air sensor module, still at the same physical location, with two tiny vented sensing elements and no text.

Add one small realistic condensate drain float switch inside the lower-right end of the drain pan, around x=1245,y=700 in the original 1677x938 coordinate space. It should be a compact white float body with a dark mounting clip and a short wire routed naturally toward the electronics. It must not cover the outlet sensor or fan.

Do not add any words, numbers, labels, symbols, callout boxes, leader lines, endpoint circles, arrows, UI panels, or watermarks. The result must be a clean engineering cutaway showing only physical hardware.
```

### Display restoration

```text
Use case: one precise restoration in an edited HVAC image.

INPUT 1 is the target edited indoor-unit image. INPUT 2 is the original reference image.

Keep INPUT 1 unchanged everywhere except its large plain gray rectangular electronics cover in the lower-right circuit-board area. Replace only that gray cover with the same realistic black digital display module seen in INPUT 2, in the same lower-right circuit-board location and matching its original proportions, perspective, bezel, and wiring. The restored module should show the same original readable display: white "24" and snowflake on the left and small green "System Healthy" status on the right.

Preserve from INPUT 1: clean white background with all old callout text and leader lines removed, the dual inlet temperature/humidity sensor, CT, outlet-air sensor, new drain float switch and wire, filters, coil, fan, casing, circuitry, pipes, camera, lighting, aspect ratio, and all other objects.

Do not add any annotation, callout, arrow, label outside the display itself, UI panel, watermark, or other new element.
```

### Drain float restoration

```text
Use case: single-object precision insertion.

Keep the supplied clean indoor HVAC cutaway image unchanged everywhere. Add ONLY one small realistic condensate drain float switch inside the lower drain pan at approximately x=1240, y=710 in this 1677 x 938 image, below the right end of the blower and left of the electronics/display area. Use a compact white cylindrical float body, dark mounting clip, and one short black wire routed neatly to the right. It must remain entirely inside the drain-pan cavity, must not obscure the existing outlet-air sensor at x≈785,y≈705, and must not touch the black digital display.

Preserve exactly the inlet dual sensor, CT, outlet sensor, black "24 / System Healthy" display, all circuitry, filters, coil, fan, pipes, casing, background, lighting, camera, aspect ratio, and absence of callouts.

Do not add text, labels, numbers, arrows, leader lines, endpoint circles, panels, symbols, watermarks, or any other object.
```

## Outdoor unit

```text
Use case: precision cleanup and completion of physical sensor hardware in an outdoor HVAC condenser cutaway.

Edit ONLY the supplied outdoor condenser cutaway. Preserve the exact chassis, coil, fan, compressor, accumulator, copper refrigerant lines, insulated suction line, control PCB, CT, contactor/terminal block, wiring, service valves, camera, aspect ratio, lighting, colors, and white background.

Remove ONLY every baked annotation box, annotation text, colored leader line, and colored endpoint circle:
- ambient temperature annotation at the left;
- pressure sensor/transducer and discharge temperature annotations at the top;
- Control PCB, CT, and Contactor/Power Terminal Area annotations at the right.
Seamlessly reconstruct the clean white background behind them. Keep all actual hardware.

Make the physical measurement points complete and visually distinct:
1. Keep the small ambient air temperature sensor at the left edge of the condenser coil around x=328,y=510.
2. Keep/refine the existing high-side pressure transducer on the copper discharge line around x=915,y=257 as a compact threaded black/brass transducer with a short wire.
3. Keep/refine the discharge temperature clamp on the copper discharge pipe around x=995,y=202 as a small black clamp thermistor with a thin wire.
4. Add a low-side suction pressure transducer on a service port of the large insulated suction line near x=1085,y=625, compact black/brass body with short wire.
5. Add a suction temperature clamp thermistor on the same insulated suction line near x=1095,y=685, visibly separate from the pressure transducer.
6. Keep the existing CT around x=1315,y=340.
7. Add a small professional voltage-sensing module/leads adjacent to the contactor terminal block around x=1315,y=435, integrated into the existing wiring and not obscuring terminals.

All coordinates refer to the original 1677 x 938 image. Sensor hardware must be realistic, compact, correctly attached, and visible at normal viewing size. Do not add words, numbers, labels, callout boxes, leader lines, endpoint circles, arrows, UI, or watermarks.
```
