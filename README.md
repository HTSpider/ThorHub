# Thor Hub

A small Windows app for your **AYN Thor** (or any Android handheld) over Wi-Fi, no cable:
play and stream both screens on your PC, send files both ways, send text in any language, and press its buttons.

## Getting started

1. **Download:** on this page press **Code > Download ZIP**, and unzip it somewhere you'll keep it (like `Documents\Thor Hub`).
2. **Open `Thor Hub.exe`.** The first time, it sets everything up in a small window. It takes a minute or two and needs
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

- **Screens:** click the top or bottom screen on the picture of the Thor to open it in a window. **Control** lets your
  mouse and keyboard play it, **Watch only** just shows it. **Sound on PC** brings the Thor's sound too.
- **Both screens:** one **AYN Thor** window with the top screen above the bottom, like the device. To stream both, add
  that one window to OBS as a **Window Capture** (*Windows 10 (1903 and up)* method).
- **Capture:** a screenshot or a recording of either screen, saved in **Downloads\From Thor**.
- **Files:** browse the Thor, **Send files** or drag them from Explorer onto the window. A card shows how much is done,
  the speed and the time left, with **Cancel**. **Copy to PC** brings files back, and **Share** copies them to the PC and
  puts them on the clipboard, ready to paste into Discord, an email or a folder with Ctrl+V.
- **Text:** type or paste text and press **Copy to Thor** (Ctrl+Enter), or **Send PC clipboard**. Then long-press a text
  box on the Thor and choose **Paste**. Any language works. **Type it** types plain English straight into the open box.
- **Buttons & apps:** wake, lock, home, back, recent apps, volume and restart. **Install an app** puts any .apk on the Thor.

The sidebar shows the battery, free space and connection, and Thor Hub reconnects by itself if the Wi-Fi drops (unless
you pressed **Disconnect**).

## The Thor Hub helper

A tiny app (25 KB) that Thor Hub puts on the Thor, during the cable setup or from **Buttons & apps > Thor Hub helper**.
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
