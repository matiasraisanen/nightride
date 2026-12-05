import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import audio_streams
from logger import Logger, describe
from paths import LOG_FILE, VLC_DIR, VLC_LIB_NAME, VLC_LOG_FILE

if VLC_DIR:
    # Use the VLC that comes with the Windows or Linux build. This must be set up before python-vlc
    # is imported.
    os.environ["PYTHON_VLC_LIB_PATH"] = os.path.join(VLC_DIR, VLC_LIB_NAME)
    os.environ["PYTHON_VLC_MODULE_PATH"] = os.path.join(VLC_DIR, "plugins")
    os.environ["VLC_PLUGIN_PATH"] = os.path.join(VLC_DIR, "plugins")
    if sys.platform == "win32":
        # libvlc.dll needs libvlccore.dll from the same folder
        _vlc_dll_dir = os.add_dll_directory(VLC_DIR)

from vlc import EventType, Instance, MediaStats, State

# A VLC call taking longer than this means the audio system is stuck
STUCK_SECONDS = 3
# How long a station gets to show up in the sound server before we call the output missing
OUTPUT_GRACE_SECONDS = 5
# Seconds to wait before each reconnect attempt when a stream drops. The last one repeats.
RETRY_DELAYS = [2, 5, 10, 30]
# Failed reconnects before showing a stream error. Reconnecting still goes on.
ATTEMPTS_BEFORE_ERROR = 3
# The stream server sends some seconds of past audio when a player connects, so the player stays
# that far behind the live stream. VLC's bitrate settles after a few seconds of playing, and if
# there is still no measurement this long after starting, something is wrong.
LAG_SETTLE_SECONDS = 4
LAG_TIMEOUT_SECONDS = 20
# A measurement outside this is wrong
MAX_LAG_SECONDS = 60
# VLC's events say that a stream failed, not why. Its own messages do, so VLC writes them to a
# file and the player copies them to the log. At most this much is read at a time.
VLC_LOG_READ_BYTES = 64 * 1024
# Past this size the file is emptied, as a stream that fails for days keeps adding to it
VLC_LOG_MAX_BYTES = 1024 * 1024
# These say nothing new: two follow every failure, the third comes whenever a stream is closed,
# also when the user changes the station, and the last come at every start of the stand-alone
# builds, which leave VLC's video plugins out
VLC_LOG_SKIP = (
    "main error: Your input can't be opened",
    "main error: VLC is unable to open the MRL",
    "http error: local stream 1 error: Cancellation",
    "main error: option vmem-",
)
# Standard MP3 bitrates, in kbit/s. VLC's measured rate is rounded to the nearest one.
MP3_BITRATES = [32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]


class AudioPlayer:
    # Plays the radio streams with VLC.
    #
    # All VLC calls run on a worker thread. If the sound server hangs, VLC can block for half a minute
    # when stopping a stream, and that must not freeze the interface.
    #
    # If the stream drops (network trouble, server restart), the worker reconnects to it.

    def __init__(self, base_url, loglevel=logging.INFO, logfile: str = LOG_FILE, vlc_args=()):
        # Set when the stream has failed to come back after several attempts
        self.error = False
        # Set while waiting to reconnect a dropped stream
        self.reconnecting = False
        # The station that should be playing, or None when stopped
        self.station = None
        # Set by VLC's callbacks when the stream ends or fails
        self.dropped = False
        self.attempts = 0
        self.retry_at = None
        self.output_checked = 0
        # Set when the stream plays but its sound doesn't reach the sound server
        self.no_output = False
        # Whether the sound server has had our stream at some point. Until it has, a missing stream
        # may be one we just can't see, so the player is restarted only if VLC is losing audio too.
        self.output_seen = False
        # Restarting the player to reach the sound server again: how many times so far, and when next
        self.output_attempts = 0
        self.output_retry_at = None
        # VLC's count of lost audio at the last output check, or None
        self.lost_before = None
        # When the current VLC call started, or None when idle
        self.busy_since = None
        self.playing_since = None
        # Seconds the audio heard is behind the live stream, or None before the first measurement.
        # Kept from the last connection until the new one is measured, as they are much alike.
        self.lag = None
        # Why the lag can't be measured, or None
        self.lag_problem = None
        # Whether the current connection has been measured
        self.lag_measured = False
        # For Help > Stream info: VLC's figures for the current connection, or None before it
        # plays, and how many times the station has been reconnected
        self.stats = None
        self.reconnects = 0
        # The volume asked for last, or None before the first
        self.wanted_volume = None
        # Set once a stream has started playing
        self.started = threading.Event()
        self.commands = queue.Queue()
        self.stopped = threading.Event()
        # The last error from the worker thread's checks, so a repeating one is logged once
        self.check_error = None
        # Why the audio output couldn't be checked, so a repeating problem is logged once
        self.output_check_problem = None
        # How far VLC's own log has been copied, and its last line, so repeats are left out
        self.vlc_log_position = 0
        self.vlc_log_last = None
        self.logger = Logger(
            module_name=__name__,
            log_file=logfile,
            log_level=loglevel,
            streamhandler=False,
            filehandler=True,
        )
        try:
            # The sound server remembers a volume for each media role, and gives it to new streams.
            # VLC's default role is shared with every video player, so ours is music.
            self.instance = Instance(
                "--input-repeat=-1", "-q", "--role=music", *self.vlc_log_args(loglevel), *vlc_args
            )
            if self.instance is None:
                # python-vlc gives None instead of raising
                raise RuntimeError("VLC could not start. Its plugins may be missing or broken.")
            self.new_player()
            self.base_url = base_url
            self.url = ""

            worker = threading.Thread(target=self.run)
            worker.daemon = True
            worker.start()
        except Exception:
            # Without VLC there is nothing to play, so the player can't go on
            self.logger.log.exception("Could not set up VLC")
            raise

    def vlc_log_args(self, loglevel):
        # Makes VLC write its errors to a file, and its warnings too with --debug. The file is
        # emptied first, so it holds this run only.
        try:
            open(VLC_LOG_FILE, "w").close()
        except OSError as e:
            self.logger.log.warning(f"VLC's own messages won't be logged: {describe(e)}")
            return ()
        verbose = 1 if loglevel <= logging.DEBUG else 0
        return ("--file-logging", f"--logfile={VLC_LOG_FILE}", "--logmode=text", f"--log-verbose={verbose}")

    def copy_vlc_log(self):
        # Copies what VLC has written since the last time to the log
        try:
            with open(VLC_LOG_FILE, "rb") as file:
                file.seek(self.vlc_log_position)
                data = file.read(VLC_LOG_READ_BYTES)
        except OSError:
            return
        # Only whole lines. VLC may be in the middle of writing the last one.
        data = data[: data.rfind(b"\n") + 1]
        self.vlc_log_position += len(data)
        for line in data.decode("utf-8", "replace").splitlines():
            line = line.strip("\ufeff \t\r")
            if not line or line.startswith("-- logger module") or line == self.vlc_log_last:
                continue
            if line.startswith(VLC_LOG_SKIP):
                continue
            self.vlc_log_last = line
            # Lines are like "access error: HTTP 404 error"
            level = logging.WARNING if re.match(r"\S+ error: ", line) else logging.DEBUG
            self.logger.log.log(level, f"VLC: {line}")
        if not data and self.vlc_log_position > VLC_LOG_MAX_BYTES:
            # All of it is copied. VLC adds to the end, so it carries on in the emptied file.
            try:
                open(VLC_LOG_FILE, "w").close()
                self.vlc_log_position = 0
            except OSError:
                pass

    def new_player(self):
        self.player = self.instance.media_player_new()
        # VLC does not raise exceptions on stream errors, so listen for its events instead.
        # A live stream that drops just "ends", without an error.
        events = self.player.event_manager()
        events.event_attach(EventType.MediaPlayerEncounteredError, self.on_dropped)
        events.event_attach(EventType.MediaPlayerEndReached, self.on_dropped)
        events.event_attach(EventType.MediaPlayerPlaying, self.on_playing)

    # VLC calls these from its own threads. Don't call back into VLC from here.

    def on_dropped(self, event):
        self.dropped = True
        self.logger.log.warning(f"Stream {self.url} stopped playing")

    def on_playing(self, event):
        # Each station is a new stream, and the sound server may give it a remembered volume, which
        # VLC then takes as its own. Set ours again.
        if self.wanted_volume is not None:
            self.commands.put(("volume", self.wanted_volume))
        if self.attempts:
            self.logger.log.info(f"Stream {self.url} is back")
        self.attempts = 0
        self.reconnecting = False
        self.error = False
        self.started.set()

    ### Commands. These return immediately, the worker thread carries them out. ###

    def play(self, station: str = "chillsynth"):
        self.logger.log.debug(f"Press play")
        self.commands.put(("play", station))

    def stop(self):
        self.logger.log.debug(f"Press stop")
        self.commands.put(("stop", None))

    def set_volume(self, volume):
        self.wanted_volume = volume
        self.commands.put(("volume", volume))

    def shutdown(self, timeout=2.0):
        # Stop playback before exiting, but don't wait forever for a stuck VLC
        self.stopped.clear()
        self.stop()
        if not self.stopped.wait(timeout):
            self.logger.log.warning("VLC did not stop in time. Exiting anyway.")

    @property
    def stuck(self):
        # Read once: the worker thread may set it to None at any moment
        busy_since = self.busy_since
        return busy_since is not None and time.time() - busy_since > STUCK_SECONDS

    ### Worker thread ###

    def run(self):
        while True:
            try:
                commands = [self.commands.get(timeout=0.5)]
            except queue.Empty:
                try:
                    self.copy_vlc_log()
                    self.check_reconnect()
                    if time.time() - self.output_checked > 1:
                        self.output_checked = time.time()
                        self.check_output()
                    self.check_lag()
                    self.check_error = None
                except Exception as e:
                    # The thread must keep going, or nothing can be played any more
                    if repr(e) != self.check_error:
                        self.check_error = repr(e)
                        self.logger.log.exception("Error checking the stream")
                continue

            # Commands may have queued up while VLC was busy. Only the newest station change
            # (or stop) and the newest volume matter.
            while True:
                try:
                    commands.append(self.commands.get_nowait())
                except queue.Empty:
                    break
            latest = {}
            for command, arg in commands:
                latest["volume" if command == "volume" else "media"] = (command, arg)

            for command, arg in latest.values():
                self.busy_since = time.time()
                try:
                    if command == "play":
                        self._play(arg)
                    elif command == "stop":
                        self._stop()
                    else:
                        self._set_volume(arg)
                except Exception:
                    self.logger.log.exception(f"VLC could not {command} {arg!r}")
                    if command == "play":
                        # Shows a stream error, instead of a station that seems to play
                        self.error = True
                finally:
                    elapsed = time.time() - self.busy_since
                    self.busy_since = None
                if elapsed > STUCK_SECONDS:
                    self.logger.log.warning(f"VLC took {elapsed:.0f} seconds to {command}")

    def _play(self, station):
        self.station = station
        self.attempts = 0
        self.reconnects = 0
        self.retry_at = None
        self.reconnecting = False
        self.error = False
        self.no_output = False
        self.output_attempts = 0
        self._start(station)

    def _start(self, station):
        self.dropped = False
        self.output_retry_at = None
        self.lost_before = None
        self.lag_measured = False
        self.stats = None
        self.url = f"{self.base_url}/{station}.mp3"
        self.media = self.instance.media_new(self.url)
        self.logger.log.debug(f"Playing url {self.url}")
        self.player.set_media(self.media)
        self.player.play()
        self.playing_since = time.time()

    def _stop(self):
        self.station = None
        self.reconnecting = False
        self.player.stop()
        self.playing_since = None
        self.no_output = False
        self.output_attempts = 0
        self.output_retry_at = None
        self.stopped.set()

    def _set_volume(self, volume):
        # volume is VLC's percentage, 0 to 99 here
        self.logger.log.debug(f"Set volume to {volume}%")
        self.player.audio_set_volume(volume)

    def check_reconnect(self):
        if not self.dropped or self.station is None:
            return
        if self.player.get_state() not in (State.Ended, State.Error):
            # A late event from a stream we already moved on from
            self.dropped = False
            return
        now = time.time()
        if self.retry_at is None:
            delay = RETRY_DELAYS[min(self.attempts, len(RETRY_DELAYS) - 1)]
            self.retry_at = now + delay
            self.reconnecting = True
            self.logger.log.warning(f"Reconnecting to {self.station} in {delay} seconds")
        elif now >= self.retry_at:
            self.retry_at = None
            self.attempts += 1
            self.reconnects += 1
            if self.attempts >= ATTEMPTS_BEFORE_ERROR and not self.error:
                self.error = True
                self.logger.log.error(f"Stream {self.url} keeps failing. Still trying.")
            self._start(self.station)

    def check_lag(self):
        # How far behind the live stream the audio is: the seconds of audio received, less the
        # seconds played. VLC doesn't know the stream's bitrate, but measures the rate it reads it at.
        if self.playing_since is None or self.reconnecting or self.error:
            return
        playing_for = time.time() - self.playing_since
        played = self.player.get_time() / 1000
        stats = MediaStats()
        self.media.get_stats(stats)
        # VLC gives bytes per microsecond
        kbits = stats.demux_bitrate * 1_000_000 * 8 / 1000
        if played > 0:
            self.stats = {
                "received": stats.read_bytes,
                # Settles after a few seconds
                "kbits": kbits if played >= LAG_SETTLE_SECONDS else None,
                # Audio that came too late to play, data that couldn't be read, and gaps in the stream
                "lost": stats.lost_abuffers,
                "corrupted": stats.demux_corrupted,
                "discontinuities": stats.demux_discontinuity,
            }
        if played >= LAG_SETTLE_SECONDS:
            nearest = min(MP3_BITRATES, key=lambda rate: abs(rate - kbits))
            if abs(nearest - kbits) <= nearest * 0.05:
                kbits = nearest
            if kbits > 0 and stats.read_bytes:
                lag = stats.read_bytes / (kbits * 1000 / 8) - played
                if 0 <= lag <= MAX_LAG_SECONDS:
                    if not self.lag_measured:
                        self.logger.log.info(f"The audio is {lag:.1f} seconds behind the live stream ({kbits:.0f} kbit/s)")
                    self.lag = lag
                    self.lag_measured = True
                    self.set_lag_problem(None)
                    return
                self.set_lag_problem(f"The audio would be {lag:.1f} seconds behind the live stream, which can't be right")
                return
        # Only when it plays: a stream that doesn't start is a different problem
        if not self.lag_measured and playing_for > LAG_TIMEOUT_SECONDS and self.player.get_state() == State.Playing:
            self.set_lag_problem(f"VLC doesn't tell how far behind the live stream the audio is (played {played:.1f} s)")

    def set_lag_problem(self, problem):
        if problem == self.lag_problem:
            return
        if problem:
            self.logger.log.warning(f"Song info can't be synced with the audio: {problem}")
            self.lag = None
        elif self.lag_problem:
            self.logger.log.info("Song info is synced with the audio again")
        self.lag_problem = problem

    def check_output(self):
        # VLC keeps saying "playing" even when it can't open the audio output, e.g. when PipeWire is stuck.
        # Check that our stream really exists in the sound server.
        if (
            self.playing_since is None
            or self.error
            or self.reconnecting
            or time.time() - self.playing_since < OUTPUT_GRACE_SECONDS
            or not audio_streams.available()
        ):
            return
        try:
            found = audio_streams.find_own_stream() is not None
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            # Can't tell. Said once, as a missing output goes unnoticed meanwhile.
            if describe(e) != self.output_check_problem:
                self.output_check_problem = describe(e)
                self.logger.log.warning(f"Could not check the audio output: {describe(e)}")
            return
        self.output_check_problem = None
        stats = MediaStats()
        self.media.get_stats(stats)
        losing = self.lost_before is not None and stats.lost_abuffers > self.lost_before
        self.lost_before = stats.lost_abuffers

        if found:
            self.output_seen = True
            self.output_attempts = 0
            self.output_retry_at = None
            if self.no_output:
                self.no_output = False
                self.logger.log.info("Audio output is back")
            return
        if not self.no_output:
            self.no_output = True
            self.logger.log.error("No audio output. Is the sound server (PipeWire or PulseAudio) stuck?")

        # Restart the player to reach the sound server again, once the output is surely gone: the
        # sound server had our stream before, or VLC is throwing audio away. Once restarting has
        # begun, it goes on until the output is back, with longer and longer waits.
        if self.output_retry_at is None:
            if self.output_attempts or self.output_seen or losing:
                delay = RETRY_DELAYS[min(self.output_attempts, len(RETRY_DELAYS) - 1)]
                self.output_retry_at = time.time() + delay
        elif time.time() >= self.output_retry_at:
            self.output_attempts += 1
            self.logger.log.warning(
                f"Restarting the player to reach the sound server again (try {self.output_attempts})"
            )
            self.busy_since = time.time()
            try:
                self.restart_player()
            finally:
                elapsed = time.time() - self.busy_since
                self.busy_since = None
            if elapsed > STUCK_SECONDS:
                self.logger.log.warning(f"VLC took {elapsed:.0f} seconds to restart")

    def restart_player(self):
        # VLC connects to the sound server when a player is made, and doesn't connect again if the
        # server restarts or the connection hangs. A new player makes a new connection.
        old = self.player
        events = old.event_manager()
        for event in (
            EventType.MediaPlayerEncounteredError,
            EventType.MediaPlayerEndReached,
            EventType.MediaPlayerPlaying,
        ):
            events.event_detach(event)
        old.stop()
        old.release()
        self.new_player()
        self._start(self.station)


if __name__ == "__main__":
    player = AudioPlayer(base_url="https://stream.nightride.fm", loglevel=logging.DEBUG)
    player.play()
    print("10 second test play of chillsynth!")
    time.sleep(10)
