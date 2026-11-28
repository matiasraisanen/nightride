# PyInstaller recipe for the Linux build: one file with Python and VLC inside. Run through
# build.sh, which first copies VLC's library and plugins into build/vlc-linux.
import glob
import os

ROOT = os.path.dirname(SPECPATH)
VLC = os.path.join(ROOT, "build", "vlc-linux")

# Given as binaries, so PyInstaller also packs the libraries they need (libmpg123, libpulse, ...)
binaries = [
    (os.path.join(VLC, "libvlc.so.5"), "vlc"),
    (os.path.join(VLC, "libvlccore.so.9"), "vlc"),
]
for plugin in glob.glob(os.path.join(VLC, "plugins", "*", "*.so")):
    binaries.append((plugin, os.path.join("vlc", os.path.relpath(os.path.dirname(plugin), VLC))))

a = Analysis(
    [os.path.join(ROOT, "radio.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=[
        (os.path.join(ROOT, "settings.ini"), "."),
        # For Help > User manual
        (os.path.join(ROOT, "MANUAL.txt"), "."),
    ],
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="nightride-linux-x86_64",
    console=True,
    upx=False,
)
