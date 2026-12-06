# Unlock an Android phone with a broken / black / dead screen (pattern lock, no ADB, no touch needed.)


![Web UI](WebUI.png)

**Your phone still runs (you hear sounds, it vibrates, the PC sees it on USB) but the display is black, cracked or the touch layer is dead. It's locked with a pattern, USB debugging was never enabled, and `adb` says `unauthorized`.**
This tool lets you enter your **pattern lock** from a PC, blind, over a USB cable.

Built and tested on a **Xiaomi Mi 10T Lite (Redmi Note 9 Pro 5G class, MIUI/HyperOS)** with a dead display, but nothing in it is Xiaomi specific. It should work on any Android phone that accepts USB input devices (Samsung, Pixel, OnePlus, Motorola ...), but only the Xiaomi has been tested. See [Other phones](#other-phones-samsung-pixel-oneplus-).

> Use it only on a phone that belongs to you. It does not bypass encryption: you still have to know the pattern.

---

## How it works (and why it works without ADB)

Android lets a USB host register a **virtual input device** through the *Android Open Accessory (AOA) protocol*. This is the same mechanism `scrcpy --otg` uses. It needs **no USB debugging and no "Allow USB debugging?" confirmation**, so it works on a locked phone with a screen you cannot see.

The usual trick (plug in a USB mouse with an OTG adapter) fails for patterns because a mouse is *relative*: you never know where the pointer is on a black screen. This tool instead registers a **stylus/pen with absolute coordinates**. The PC always knows exactly where the "finger" is, and the web page shows it on a picture of the phone.

With **TalkBack** enabled, the phone speaks the item under the pen ("Element 7"), so you can *hear* that the pen is on the right dot and calibrate it. Then the tool draws the whole pattern for you.

## What you need

- A PC with **Linux** (tested and confirmed with Xiaomi 10T Lite 5G). macOS probably works with `libusb`. Windows needs a WinUSB driver (Zadig) and is untested. 
- Python 3 and `libusb` (`sudo pacman -S libusb` / `sudo apt install libusb-1.0-0`).
- A USB data cable.
- The phone must be **switched on and responding to USB** (the PC lists it in `lsusb`).
- **TalkBack switched on** on the phone, if you want audio feedback to calibrate. If it is not on, it can often be enabled blind (see [Enable TalkBack blind](#enable-talkback-without-seeing-the-screen)). Without it the tool still draws the pattern, but you have to trust the default grid position.
- You must **know your pattern**.

## Quick start

```sh
git clone https://github.com/AndiGr95/Android-Phone-Unlock.git
cd Android-Phone-Unlock
./run.sh
```

`run.sh` creates a virtualenv, installs `pyusb`, starts the helper and opens **http://127.0.0.1:8765**.

1. **Close scrcpy / any other program that uses the phone over USB.**
2. Plug in the phone, wake it with the power button, swipe/open to the pattern screen.
3. Click near the top of the phone picture. TalkBack should announce clock or battery. This proves the virtual pen is working.
4. Press `7`, `5`, `3` ... The pen jumps onto that dot and hovers. Listen for "Element 7". If it is wrong, nudge with the arrow keys until it is right, then press `C` and the dot number to save the position.
5. Type your pattern into the **Pattern** box (dots numbered 1-9, left to right, top to bottom) and press **Draw pattern**.

Keys: arrows nudge (Shift = 50 px, Alt = 2 px), `1`-`9` jump to dot, `C` + digit calibrate, `Esc` lift/abort, right-click lifts the pen.
Live mode: tick "Live" and hold the left mouse button in the picture to draw by hand.

```
1 2 3
4 5 6
7 8 9
```

Calibration is saved in `calibration.json`. Two opposite corner dots (for example 7 and 3) are enough; the rest of the 3x3 grid is fitted.

### Options

```sh
./run.sh --width 1080 --height 2400      # your phone's screen resolution in portrait pixels
./run.sh --mode mouse                    # fallback: relative mouse like scrcpy --otg (position only estimated)
./run.sh --vid 18d1 --pid 4ee2           # pick a specific USB device (hex ids from lsusb)
./run.sh --port 9000 --no-browser
```

## Other phones (Samsung, Pixel, OnePlus, ...)

1. Find the screen resolution (spec sheet, e.g. 1080x2340) and pass it with `--width` / `--height`.
2. The default dot positions are a guess for a 1080x2400 MIUI pattern screen and scale with the resolution. Other manufacturers put the grid elsewhere, so **calibrate** with `C` + dot number as above. That's the whole point of the audio feedback.
3. If the phone's USB vendor ID is not Google (`18d1`) or Xiaomi (`2717`), look it up with `lsusb` and pass `--vid`.
4. If pen mode does nothing at all, try `--mode mouse`.

Reports for other models are very welcome. Please open an issue with model, Android version, which mode worked and whether calibration was needed.

## Enable TalkBack without seeing the screen

Skip this if TalkBack is already on. Options that may work on a phone you cannot see (vendor dependent, untested here):

- Hold **Volume Up + Volume Down** for ~3 seconds (works only if the shortcut was configured earlier).
- Use an OTG keyboard: some Android versions enable TalkBack with a key shortcut.

If none of these apply, you can still use the tool without audio feedback: click the dots in the picture, check the orange path, and draw.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Phone not found on USB` | Cable is charge-only, or phone is off. Check `lsusb`. Pass `--vid/--pid`. |
| `Could not register the HID device over AOA` | scrcpy or adb server still holds the phone (`pkill scrcpy`; `adb kill-server`). Or USB permission is missing: run as a user with access, or add a udev rule for your vendor ID. |
| Pen does nothing | Try `--mode mouse`. Wake the phone first. Make sure the screen is on (power button once). |
| TalkBack announces the wrong dot | Calibrate: nudge with arrows, then `C` + dot number. |
| Pattern is drawn but rejected | Increase **Speed** (slower), **Hold at start**, and **Pause at dot**. Switch **Method** between *touch* and *hover*. Confirm calibration for dots 1, 3, 7, 9. |
| Phone asks for the PIN/password | After a reboot Android requires the primary credential. Pattern drawing only works for the pattern screen. |
| "Try again in 30 seconds" | Android locks you out after 5 wrong attempts. Wait it out. The tool counts attempts in the page. |

Hovering across 4 or more dots counts as a failed attempt when TalkBack is on. Jumping onto a single dot is safe.

## Other ways to get your data (try these first if they apply)

- **USB debugging already authorised on this PC?** Then `adb` and `scrcpy` work normally and you don't need this.
- **Cloud backup** (Google Photos, Google One backup, Xiaomi Cloud, Samsung Cloud): the data may already be there.
- **Screen mirroring / external display:** some phones output video over USB-C DisplayPort. Then you can see the screen while using this tool. Check your phone specifications.
- **Replace the screen:** Can sometimes be a less time consuming fix. 

## FAQ

**How do I unlock an Android phone with a broken screen if USB debugging is off?**
Use an AOA virtual input device as this tool does. It needs no debugging and no authorisation prompt.

**Can I enter a pattern lock with a USB mouse and OTG adapter?**
Yes, but a mouse is relative so you can't know where it is on a black screen. That is why this tool uses an absolute pen.

**Does this work with a black screen / dead display / dead touch?**
Yes, the phone only has to run and talk USB.

**Will it work with a PIN or password?**
The PIN/password screens need keystrokes, not a pattern. Plugging in a USB keyboard through OTG usually works for those, and this tool is not needed.

**Is it safe? Does it wipe data?**
It sends ordinary input events. It never resets or wipes anything. Wrong guesses count as failed attempts like on the phone.

## Keywords

unlock android phone broken screen, pattern lock black screen, android dead display pattern unlock, unlock phone without touch screen, android adb unauthorized broken screen, usb debugging not enabled broken screen, recover data from phone with broken screen, scrcpy otg pattern lock, android open accessory HID stylus, AOA virtual pen, TalkBack unlock pattern, Xiaomi Mi 10T Lite broken screen, Redmi Note 9 Pro 5G screen black unlock, MIUI pattern unlock blind, Samsung Pixel OnePlus broken screen pattern.

## Credits

Same underlying idea as [scrcpy](https://github.com/Genymobile/scrcpy) `--otg` (AOA HID). Uses [PyUSB](https://github.com/pyusb/pyusb).

## License

Pick one before publishing (MIT is a common choice) and add a `LICENSE` file.
