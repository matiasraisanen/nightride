# Nightride

A terminal player for [Nightride FM](https://nightride.fm/) synthwave radio, in the style of the MS-DOS programs of the early 90s: pull-down menus, dialog boxes and drop shadows, in a terminal window.

![The player: the main screen, the theme preview, browsing the stations and changing the volume](./images/player.gif)

- All the Nightride FM stations, with the song playing now and the last 10 played
- Look up any song on Bandcamp and elsewhere
- A stereo VU meter, and seven colour themes
- Keyboard and mouse
- Updates itself from the Help menu, when you say so

This is an unofficial player, not made by Nightride FM. The music and the song info come from their public streams.

## Install

<details>
<summary><b>Windows</b></summary>

1. Download `nightride-setup.exe` from the [latest release](https://github.com/matiasraisanen/nightride/releases/latest).
2. Run it. It installs for you only, so it doesn't ask for administrator rights.
3. Start *Nightride player* from the Start menu.

Windows may say *Windows protected your PC*, because the installer isn't signed with a paid certificate. Click *More info*, then *Run anyway*.

Python and VLC are included. It looks best in [Windows Terminal](https://aka.ms/terminal), the default terminal on Windows 11.

</details>

<details>
<summary><b>Linux</b></summary>

1. Download `nightride-linux-x86_64` from the [latest release](https://github.com/matiasraisanen/nightride/releases/latest).
2. Make it runnable, and put it where your terminal finds it:

   ```
   chmod +x nightride-linux-x86_64
   mv nightride-linux-x86_64 ~/.local/bin/nightride
   ```

3. Run `nightride` in any terminal.

Python and VLC are included. It needs a 64-bit PC with glibc 2.36 or newer: Debian 12, Ubuntu 22.10, Fedora 37 and later. The VU meter needs `parec` and `pactl`, which come with PulseAudio and PipeWire on most desktops.

On an older Linux, install [VLC](https://www.videolan.org/vlc/) and [uv](https://docs.astral.sh/uv/), then:

```
uv tool install git+https://github.com/matiasraisanen/nightride
```

</details>

<details>
<summary><b>macOS</b></summary>

There is no stand-alone program for macOS yet. Install it with [Homebrew](https://brew.sh/) and [uv](https://docs.astral.sh/uv/):

```
brew install --cask vlc
brew install uv
uv tool install git+https://github.com/matiasraisanen/nightride
```

Then run `nightride` in any terminal.

The VU meter needs macOS 14.2 or newer. To measure the music, it records the player's own sound, and nothing is saved or sent anywhere. macOS asks about this the first time, and the question names your terminal app, as the player runs inside it. If you say no, the player runs without the meter. With the meter off (V), nothing is recorded.

The player is tested on GitHub's macOS machines, not on a real Mac, so please [open an issue](https://github.com/matiasraisanen/nightride/issues) if something doesn't work.

</details>

To update on Windows and Linux, choose *Help* → *Check for updates* in the player. With uv, run `uv tool upgrade nightride`.

## How to use

Start it and look around: **F10** opens the menus, and **F1** shows the keys. The rest is in the [user manual](./MANUAL.txt), also in the player under *Help* → *User manual*.

## Settings and log

| | Linux and macOS | Windows |
|---|---|---|
| Settings | `~/.config/nightride/settings.ini` | `%APPDATA%\nightride\settings.ini` |
| Log | `~/.local/state/nightride/radio.log` | `%APPDATA%\nightride\radio.log` |
| VLC's messages | `~/.local/state/nightride/vlc.log` | `%APPDATA%\nightride\vlc.log` |

The everyday settings are in the player, in the *Options* and *Theme* menus. The file has the rest, with comments, and the manual lists them all. If something goes wrong, the log says why.

## Development

<details>
<summary>Running from source</summary>

Clone the repository and install it from the project folder with `--editable`. The `nightride` command then runs the code in that folder:

```
uv tool install --editable .
```

Or run it without installing:

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python radio.py
```

This needs VLC installed. On Windows, use 64-bit VLC if your Python is 64-bit.

</details>

<details>
<summary>Building the stand-alone versions</summary>

Both pack the player, Python and VLC together with [PyInstaller](https://pyinstaller.org/), and need [uv](https://docs.astral.sh/uv/) or Python installed.

**Windows**, with 64-bit Python if not uv, in the project folder:

```
powershell -ExecutionPolicy Bypass -File windows\build.ps1
```

It downloads VLC, checks it, and puts the player in `dist\nightride\`. With [Inno Setup 6](https://jrsoftware.org/isinfo.php) installed, it also makes the installer `dist\nightride-setup.exe` ([windows/nightride.iss](./windows/nightride.iss)).

**Linux**, with VLC's library and plugins installed (on Debian and Ubuntu, `sudo apt install libvlc5 vlc-plugin-base`):

```
linux/build.sh
```

It makes the one-file program `dist/nightride-linux-x86_64`. That runs on Linux versions with the same or a newer glibc than the build machine's.

GitHub builds both ([.github/workflows/build.yml](./.github/workflows/build.yml)), the Linux one on Debian 12, and tries each by playing a station for a few seconds. It also installs the player with uv on macOS and tries it there.

- **For a release:** set the version in `pyproject.toml` and `VERSION` in `radio.py`, then publish a release whose tag is that version, like `v2.0.0`. The build attaches `nightride-setup.exe` and `nightride-linux-x86_64` to the release.
- **To try a build:** pull requests are built, and *Actions* → *Build* → *Run workflow* builds any branch. The files are a download on the run.

The icon is [windows/nightride.svg](./windows/nightride.svg). After changing it, `python windows/make_icon.py` (with `cairosvg` and `pillow` installed) makes `windows/nightride.ico` again.

</details>

## License

[GPL-3.0](./LICENSE). The stand-alone versions include [VLC](https://www.videolan.org/), licensed under the GNU LGPL and GPL.
