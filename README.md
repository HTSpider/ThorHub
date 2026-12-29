# Thor Hub

A small Windows app for your **AYN Thor** (or any Android handheld) over Wi-Fi, no cable:
play and stream both screens on your PC, send files both ways, send text in any language, and press its buttons.

## Getting started

1. **Download:** get **Thor-Hub.zip** from the [latest release](https://github.com/HTSpider/ThorHub/releases/latest), and extract all of it somewhere you'll keep it (like `Documents\Thor Hub`).
2. **Open `Thor Hub.exe`** in the extracted folder (it needs the `hub` folder beside it). The first time, it sets everything up in a small window. It takes a minute or two and needs
   the internet. It installs Python 3.13 and [scrcpy](https://github.com/Genymobile/scrcpy) with winget if you don't
   have them, asking first, and adds Thor Hub to the Start menu and the desktop. After that it opens straight away.
   Windows may say it "protected your PC" because the exe isn't signed. Press **More info > Run anyway**.
   The exe is built from [`launcher/Launcher.cs`](launcher/Launcher.cs) by `launcher\build.cmd` if you'd rather build it yourself.
3. **Connect the Thor**, in either of two ways:
   - **With the cable, once:** on the Thor, switch on USB debugging (**Settings > About**, tap **Build number** 7 times,
     then **Settings > System > Developer options > USB debugging**). Plug it in and run **Set up Thor (cable).bat**.
     When it says so, unplug it. From then on Thor Hub finds the Thor over Wi-Fi by itself, even after a restart.
   - **No cable:** on the Thor, **Developer options > Wireless debugging > Pair device with pairing code**, then type
     the address and code into Thor Hub.

   Keep the Thor and the PC on the same Wi-Fi. If the Thor asks *Allow wireless debugging on this network?*, tick
   **Always allow**.

To pin it, right-click Thor Hub's taskbar button and choose **Pin to taskbar**.

## What it does

- **Screens:** pick **Top**, **Both** or **Bottom** and press **Play**. The Thor plays inside Thor Hub's own window, with
  your mouse and keyboard, and there's a full screen button. To stream it, add the Thor Hub window to OBS as a
  **Window Capture** (*Windows 10 (1903 and up)* method).
- **Sound:** **Sound on PC** plays the Thor's sound on this PC with very little delay, with or without the screens, and
  shows the delay next to it. **Sound on Thor** puts it back straight away.
- **Screenshot and Record:** saved in **Downloads\From Thor**.
- **Send text:** type or paste text and press **Copy to Thor**, then long-press a text box on the Thor and choose
  **Paste**. Any language works. **Type it** types plain English straight into the open box.
- **Files:** browse the Thor, **Send files** or drag them from Explorer onto the window. **Copy to PC** brings files back,
  **Share** also puts them on the clipboard, ready to paste into Discord or an email, and **Move** and **Delete** tidy
  up the Thor.

If the Wi-Fi drops, Thor Hub reconnects by itself and brings back the picture, the sound and any file it was copying.

After the first connection it uses adb's plain Wi-Fi port (5555) until the Thor restarts, because it drops far less than
Wireless debugging. It isn't encrypted, but the Thor still only lets in computers you've allowed. To stay on Wireless
debugging, put `"simple_link": false` in `user-data\thor-wireless.json`.

## The Thor Hub helper

A tiny app (25 KB) that Thor Hub puts on the Thor, during the cable setup or the first time you press **Copy to Thor**.
It does two things, and nothing else: it puts text from the PC on the Thor's clipboard (Android doesn't let the PC do
that directly), and it switches **Wireless debugging** back on after a restart. Only the PC, over adb, can talk to it.
Its source is in [`helper-app`](helper-app). Thor Hub downloads the built helper from this repo's **Releases** page.
Without the helper everything else still works.

## Folders

| Folder | What's in it |
| --- | --- |
| `hub` | Thor Hub itself (Python and one HTML page, shown with [pywebview](https://pywebview.flowrl.com)) |
| `helper-app` | The Thor Hub helper for Android. `build.cmd` builds it (needs JDK 17+ and the Android SDK) |
| `launcher` | The source of `Thor Hub.exe` |
| `tests` | `.venv\Scripts\python.exe tests\test_thor_hub.py` checks the hub with a pretend Thor |

It talks to the Thor with adb. It uses the Android SDK's adb if you have one, otherwise the copy that comes with scrcpy.
