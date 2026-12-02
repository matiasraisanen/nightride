#!/usr/bin/env bash
# Builds the stand-alone Linux version: one file, dist/nightride-linux-x86_64, with Python and VLC
# inside, so nothing needs to be installed to run it.
#
# Run from anywhere: linux/build.sh
#
# Needs VLC's library and plugins to copy from, and uv or Python 3 with venv. On Debian and Ubuntu:
#   sudo apt install libvlc5 vlc-plugin-base
#
# The result runs on Linux versions with the same or a newer glibc than the one it was built on, so
# GitHub builds it on an older Debian.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT=$PWD
BUILD=$ROOT/build
DIST=$ROOT/dist

# The VLC plugins needed to play an MP3 internet radio stream, out of the hundreds VLC has. Each
# brings the libraries it needs, so leaving out the rest keeps the file small.
VLC_PLUGINS=(
    access/libhttp_plugin.so
    access/libhttps_plugin.so
    misc/libgnutls_plugin.so
    keystore/libmemory_keystore_plugin.so
    stream_filter/libprefetch_plugin.so
    stream_filter/libcache_read_plugin.so
    stream_filter/libcache_block_plugin.so
    demux/libes_plugin.so
    packetizer/libpacketizer_mpegaudio_plugin.so
    codec/libmpg123_plugin.so
    audio_filter/libaudio_format_plugin.so
    audio_filter/libsamplerate_plugin.so
    audio_filter/libugly_resampler_plugin.so
    audio_filter/libscaletempo_plugin.so
    audio_filter/libtrivial_channel_mixer_plugin.so
    audio_filter/libsimple_channel_mixer_plugin.so
    audio_mixer/libfloat_mixer_plugin.so
    audio_mixer/libinteger_mixer_plugin.so
    # PulseAudio and PipeWire, ALSA, and none at all for --test-stream --no-sound
    audio_output/libpulse_plugin.so
    audio_output/libalsa_plugin.so
    audio_output/libadummy_plugin.so
    logger/libconsole_logger_plugin.so
    # Writes VLC's errors to vlc.log, which the player copies to its own log
    logger/libfile_logger_plugin.so
)

### Version ###

# The release takes its version from pyproject.toml, and --version and the About box from radio.py
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
app_version=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' radio.py)
if [ "$version" != "$app_version" ]; then
    echo "pyproject.toml says version $version, but VERSION in radio.py is $app_version" >&2
    exit 1
fi

### VLC ###

vlc_lib_dir=""
for dir in /usr/lib/x86_64-linux-gnu /usr/lib64 /usr/lib; do
    if [ -f "$dir/libvlc.so.5" ] && [ -d "$dir/vlc/plugins" ]; then
        vlc_lib_dir=$dir
        break
    fi
done
if [ -z "$vlc_lib_dir" ]; then
    echo "VLC's library not found. On Debian and Ubuntu: sudo apt install libvlc5 vlc-plugin-base" >&2
    exit 1
fi

vlc=$BUILD/vlc-linux
rm -rf "$vlc"
mkdir -p "$vlc/plugins"
cp -L "$vlc_lib_dir/libvlc.so.5" "$vlc_lib_dir/libvlccore.so.9" "$vlc"
for plugin in "${VLC_PLUGINS[@]}"; do
    source=$vlc_lib_dir/vlc/plugins/$plugin
    if [ ! -f "$source" ]; then
        echo "The VLC plugin $source is missing. On Debian and Ubuntu: sudo apt install vlc-plugin-base" >&2
        exit 1
    fi
    mkdir -p "$vlc/plugins/$(dirname "$plugin")"
    cp "$source" "$vlc/plugins/$plugin"
done

### Python ###

venv=$BUILD/venv-linux
if command -v uv >/dev/null; then
    uv venv --allow-existing --python 3.12 "$venv"
    VIRTUAL_ENV=$venv uv pip install -r requirements.txt "pyinstaller>=6.11,<7"
else
    python3 -m venv "$venv"
    "$venv/bin/python" -m pip install -r requirements.txt "pyinstaller>=6.11,<7"
fi

### Build ###

"$venv/bin/pyinstaller" --noconfirm --clean \
    --distpath "$DIST" --workpath "$BUILD/pyinstaller-linux" \
    linux/nightride.spec

echo
echo "Done: $DIST/nightride-linux-x86_64"
