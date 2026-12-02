# Nightride

A terminal player for [Nightride FM](https://nightride.fm/) synthwave radio, in the style of the MS-DOS programs of the early 90s: pull-down menus, dialog boxes and drop shadows, in a terminal window.

![The player: the main screen, the theme preview, browsing the stations and changing the volume](./images/player.gif)

This is an unofficial player, not made by Nightride FM. The music and the song info come from their public streams.

## Features

- All the Nightride FM stations: nightride, chillsynth, datawave, spacesynth, darksynth, horrorsynth and ebsm
- The song playing now, and the last 10 songs played. Station jingles and live shows are marked as such.
- Find the song on Bandcamp, Spotify, YouTube or Google. Spotify opens the song itself when the stream says which one it is.
- A stereo VU meter that measures the music itself
- Seven colour themes, from synthwave neon to a green CRT monitor
- Works with the keyboard and the mouse
- Linux and Windows, as stand-alone programs that need nothing else installed
- macOS, installed with uv

## Install

### Windows

1. Download `nightride-setup.exe` from the [latest release](https://github.com/matiasraisanen/nightride/releases/latest).
2. Run it. It installs the player for you only, so it doesn't ask for administrator rights.
3. Start *Nightride player* from the Start menu.

Windows may say *Windows protected your PC*, because the installer isn't signed with a paid certificate. Click *More info*, then *Run anyway*. *Installed apps* in the Windows settings uninstalls it.

Python and VLC are included, so nothing else needs to be installed. It looks best in [Windows Terminal](https://aka.ms/terminal), the default terminal on Windows 11.

To update, choose *Help* → *Check for updates* → *Update* in the player. It downloads the new installer and asks before running it.

### Linux

1. Download `nightride-linux-x86_64` from the [latest release](https://github.com/matiasraisanen/nightride/releases/latest).
2. Make it runnable, and put it where your terminal finds it as the `nightride` command:

       chmod +x nightride-linux-x86_64
       mv nightride-linux-x86_64 ~/.local/bin/nightride

3. Run it from any terminal:

       nightride

Python and VLC are included, so nothing else needs to be installed. It runs on 64-bit PCs with glibc 2.36 or newer: Debian 12, Ubuntu 22.10, Fedora 37 and later. On older ones, such as Ubuntu 22.04, install it with uv instead. The VU meter needs `parec` and `pactl`, which come with PulseAudio and PipeWire on most desktops.

To update, choose *Help* → *Check for updates* → *Update* in the player. It downloads the new program, and puts it in place of the old one when the player restarts or closes, so keep it in a folder you can write to, like `~/.local/bin`.

#### With uv

Or install it with [uv](https://docs.astral.sh/uv/), which keeps it up to date with the code. This needs [VLC](https://www.videolan.org/vlc/) installed for the audio.

1. Install VLC. On Debian and Ubuntu:

       sudo apt update && sudo apt install vlc

2. Install the player as the `nightride` command:

       uv tool install git+https://github.com/matiasraisanen/nightride

3. Run it from any terminal:

       nightride

### macOS

There is no stand-alone program for macOS yet. Install the player with [uv](https://docs.astral.sh/uv/) instead:

1. Install [VLC](https://www.videolan.org/vlc/) in the Applications folder, from its website or with Homebrew:

       brew install --cask vlc

2. Install uv, if you don't have it:

       brew install uv

3. Install the player as the `nightride` command:

       uv tool install git+https://github.com/matiasraisanen/nightride

4. Run it from any terminal:

       nightride

The VU meter needs macOS 14.2 or newer. To measure the music, it records the player's own sound, and nothing is saved or sent anywhere. macOS asks about this the first time, and the question names your terminal app, as the player runs inside it. If you say no, the player runs without the meter. With the meter off (V), nothing is recorded.

The player is tested on GitHub's macOS machines, not on a real Mac, so please [open an issue](https://github.com/matiasraisanen/nightride/issues) if something doesn't work.

### From source

To change the code, clone the repository and install it from the project folder with `--editable`. The command then runs the code in that folder, so changes show up without reinstalling:

    uv tool install --editable .

Or run it without installing, in a virtual environment:

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python radio.py

On Windows, this needs VLC installed, and 64-bit VLC if your Python is 64-bit.

## How to use

Change the station with **←** **→** or **1**–**7**, and the volume with **↑** **↓**. **F10** opens the menus, and **F1** shows all the keys.

The user manual, [MANUAL.txt](./MANUAL.txt), tells the rest: the keys and menus, Recently played, Find this song, the mouse, the song info sync, Stream info, the settings and files, the command line options, and troubleshooting. In the player, *Help* → *User manual* opens it in your text editor. It comes with the stand-alone versions too.

## Building the stand-alone versions

Both pack the player, Python and VLC together with [PyInstaller](https://pyinstaller.org/), and need [uv](https://docs.astral.sh/uv/) or Python installed.

**Windows**, with 64-bit Python if not uv, in the project folder:

    powershell -ExecutionPolicy Bypass -File windows\build.ps1

It downloads VLC, checks it, and puts the player in `dist\nightride\`. With [Inno Setup 6](https://jrsoftware.org/isinfo.php) installed, it also makes the installer `dist\nightride-setup.exe` ([windows/nightride.iss](./windows/nightride.iss)).

**Linux**, with VLC's library and plugins installed (on Debian and Ubuntu, `sudo apt install libvlc5 vlc-plugin-base`):

    linux/build.sh

It takes the VLC plugins needed for an internet radio stream, and makes the one-file program `dist/nightride-linux-x86_64`. That runs on Linux versions with the same or a newer glibc than the build machine's.

GitHub builds both ([.github/workflows/build.yml](./.github/workflows/build.yml)), the Linux one on Debian 12, and tries each by playing a station for a few seconds:

- **For a release:** set the version in `pyproject.toml` and `VERSION` in `radio.py`, then publish a release whose tag is that version, like `v2.0.0`. The build attaches `nightride-setup.exe` and `nightride-linux-x86_64` to the release.
- **To try a build:** pull requests are built, and *Actions* → *Build* → *Run workflow* builds any branch. The files are a download on the run.

It also installs the player with uv on macOS, and tries it there. There is no macOS build yet.

The icon is [windows/nightride.svg](./windows/nightride.svg), and [windows/nightride-alt.svg](./windows/nightride-alt.svg) is a spare in other colours. After changing the icon, `python windows/make_icon.py` (with `cairosvg` and `pillow` installed) makes `windows/nightride.ico` again.

## Code

| File | |
|---|---|
| [radio.py](./radio.py) | The interface: drawing the screens, keys, mouse and menus |
| [screen.py](./screen.py) | Draws on the terminal, sending only what changed |
| [nightride_api.py](./nightride_api.py) | Reads the song info stream, and keeps the recently played songs |
| [audio_player.py](./audio_player.py) | Plays the audio streams with VLC, and reconnects when they drop |
| [level_meter.py](./level_meter.py) | Measures the audio level for the VU meter |
| [audio_streams.py](./audio_streams.py) | Finds the player's own audio stream in PulseAudio or PipeWire |
| [win_audio.py](./win_audio.py) | Finds the player's own audio session on Windows, and reads its level |
| [mac_audio.py](./mac_audio.py) | Records the player's own sound on macOS, for the VU meter |
| [settings.py](./settings.py) | Reads and saves settings.ini, with defaults for anything missing |
| [paths.py](./paths.py) | Where the settings, log and history files go |
| [logger.py](./logger.py) | Logging, with old entries trimmed away |
| [windows/](./windows/) | The Windows build |

## License

[GPL-3.0](./LICENSE). The Windows version includes [VLC](https://www.videolan.org/), licensed under the GNU LGPL and GPL.
