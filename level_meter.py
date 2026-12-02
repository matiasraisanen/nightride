import array
import logging
import math
import shutil
import subprocess
import sys
import threading
import time
import audio_streams
from logger import Logger, describe
from paths import LOG_FILE

if sys.platform == "win32":
    try:
        import win_audio
    except ImportError:
        win_audio = None
elif sys.platform == "darwin":
    try:
        import mac_audio
    except OSError:
        mac_audio = None

RATE = 22050
CHUNK_FRAMES = RATE // 20  # 50 ms of audio per measurement
CHUNK_BYTES = CHUNK_FRAMES * 2 * 4  # stereo, 32-bit float
# On Windows, the session's peak meter is read this often, and the highest value is shown every 50 ms
WIN_POLL_SECONDS = 0.01
# Windows gives the loudest samples, which in music run about 9 dB above the average level the Linux
# meter shows (measured on chillsynth and ebsm). Taken off, so both meters read alike.
WIN_PEAK_TO_AVERAGE_DB = 9.0
FLOOR_DB = -40.0  # Level shown as an empty meter
CEILING_DB = 0.0  # Level shown as a full meter
DECAY_DB_PER_SECOND = 24.0
PEAK_HOLD_SECONDS = 1.5


class LevelMeter:
    # Measures the radio's audio level for the VU meter.
    #
    # On Linux, VLC plays through PulseAudio (or PipeWire's PulseAudio layer). We find VLC's stream there
    # by our process id and record just that stream with parec. The recording is taken after the stream's
    # volume is applied, so we add the volume back to show the level of the music itself.
    #
    # On macOS 14.2 and newer, we tap our own process's sound (see mac_audio.py). That too is recorded
    # after the volume is applied, so the volume is added back.
    #
    # On Windows, we find our audio session by process id and read its peak meter (see win_audio.py).
    # That meter measures before the volume is applied, so nothing is added back. It gives the loudest
    # samples rather than the average, so WIN_PEAK_TO_AVERAGE_DB is taken off.

    def __init__(self, loglevel=logging.INFO, logfile: str = LOG_FILE):
        self.logger = Logger(
            module_name=__name__,
            log_file=logfile,
            log_level=loglevel,
            streamhandler=False,
            filehandler=True,
        )

        # Recording only runs while the meter is enabled
        self.enabled = False
        self.levels = [FLOOR_DB, FLOOR_DB]
        self.peaks = [FLOOR_DB, FLOOR_DB]
        self.peak_times = [0.0, 0.0]
        self.updated = 0.0
        # The player's volume, 0 to 100. Only the macOS meter needs it, as it can't ask the sound system.
        self.volume = 100

        if sys.platform == "win32":
            self.available = win_audio is not None
            # Why the meter isn't available, shown when trying to turn it on
            self.missing = "VU meter needs pycaw"
            run = self.run_windows
        elif sys.platform == "darwin":
            self.available = mac_audio is not None and mac_audio.SUPPORTED
            self.missing = "VU meter isn't available" if mac_audio is None else "VU meter needs macOS 14.2"
            run = self.run_mac
        else:
            self.available = bool(shutil.which("parec") and audio_streams.available())
            self.missing = "VU meter needs parec and pactl"
            run = self.run
        if not self.available:
            self.logger.log.warning(self.missing)
            return

        thread = threading.Thread(target=run)
        thread.daemon = True
        thread.start()

    def get(self):
        # Returns ([left, right] levels, [left, right] peaks) in dB.
        # If no audio has arrived lately (paused, buffering, muted), let the meter fall.
        idle = max(0.0, time.time() - self.updated - 0.1)
        decay = DECAY_DB_PER_SECOND * idle
        levels = [max(FLOOR_DB, level - decay) for level in self.levels]
        peaks = [max(FLOOR_DB, peak - decay) for peak in self.peaks]
        return levels, peaks

    def run(self):
        # The last problem logged, so one that repeats every second is logged once
        last_problem = None
        while True:
            stream = self.find_stream() if self.enabled else None
            if stream is None:
                time.sleep(0.5)
                continue
            try:
                problem = self.record(*stream)
                if problem and problem != last_problem:
                    self.logger.log.warning(f"VU meter: {problem}")
            except Exception as e:
                problem = repr(e)
                if problem != last_problem:
                    self.logger.log.exception("VU meter recording failed")
            last_problem = problem
            if problem:
                # Don't start parec again and again
                time.sleep(1)

    def find_stream(self):
        # Returns (sink input index, volume in dB) of our own audio stream, or None
        try:
            return audio_streams.find_own_stream()
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            self.logger.log.debug(f"Could not list audio streams: {e}")
            return None

    def record(self, index, gain_db):
        # Shows the stream's levels until it goes away. Returns None, or what went wrong if parec
        # stopped before any audio came.
        self.logger.log.debug(f"Recording audio stream {index} for the VU meter")
        process = subprocess.Popen(
            [
                "parec",
                f"--monitor-stream={index}",
                "--format=float32le",
                f"--rate={RATE}",
                "--channels=2",
                "--latency-msec=50",
                "--raw",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        checked = time.time()
        got_audio = False
        try:
            while self.enabled:
                data = process.stdout.read(CHUNK_BYTES)
                if len(data) < CHUNK_BYTES:
                    if got_audio:
                        # The stream went away, e.g. when changing stations
                        return None
                    process.wait(timeout=1)
                    error = process.stderr.read().decode(errors="replace").strip()
                    return f"parec stopped (exit code {process.returncode}): {error or 'no message'}"
                got_audio = True
                samples = array.array("f", data)
                levels = [self.to_db(self.rms(channel)) for channel in (samples[0::2], samples[1::2])]
                self.update(levels, gain_db)

                # Follow volume changes, and notice if VLC has moved to a new stream
                if time.time() - checked > 1:
                    checked = time.time()
                    stream = self.find_stream()
                    if stream is None or stream[0] != index:
                        return None
                    gain_db = stream[1]
            return None
        finally:
            process.kill()
            process.wait()
            process.stdout.close()
            process.stderr.close()

    ### Windows ###

    def run_windows(self):
        win_audio.init_thread()
        last_problem = None
        while True:
            session = self.find_session() if self.enabled else None
            if session is None:
                time.sleep(0.5)
                continue
            try:
                self.meter_session(session)
                last_problem = None
            except Exception as e:
                # Tried again every second, so a repeating error is logged once
                if repr(e) != last_problem:
                    self.logger.log.exception("VU meter failed")
                last_problem = repr(e)
                time.sleep(1)

    def find_session(self):
        try:
            return win_audio.find_own_session()
        except Exception as e:
            self.logger.log.debug(f"Could not list audio sessions: {e}")
            return None

    def meter_session(self, session):
        self.logger.log.debug("Reading the audio session's meter for the VU meter")
        # -inf mutes the meter, 0 leaves the levels as they are
        gain_db = -math.inf if session.silenced() else 0.0
        checked = time.time()
        # The highest raw peaks in the last second, for the debug log
        second_peaks = [0.0, 0.0]
        while self.enabled:
            # The highest peak of each channel over one measurement
            peaks = [0.0, 0.0]
            end = time.time() + CHUNK_FRAMES / RATE
            while time.time() < end:
                peaks = [max(old, new) for old, new in zip(peaks, session.peaks())]
                time.sleep(WIN_POLL_SECONDS)
            self.update([self.to_db(value) - WIN_PEAK_TO_AVERAGE_DB for value in peaks], gain_db)
            second_peaks = [max(old, new) for old, new in zip(second_peaks, peaks)]

            # Follow volume changes, and notice if the sound has moved, e.g. to another output device
            if time.time() - checked > 1:
                checked = time.time()
                if self.logger.log.isEnabledFor(logging.DEBUG):
                    volume, muted = session.volume_setting()
                    raw = ", ".join(f"{value:.3f} ({self.to_db(value):.1f} dB)" for value in second_peaks)
                    shown = ", ".join(f"{level:.1f}" for level in self.levels)
                    self.logger.log.debug(
                        f"VU meter: raw peaks {raw}, {session.channels} channels, session volume {volume:.3f}, "
                        f"muted {muted}, shown {shown} dB"
                    )
                second_peaks = [0.0, 0.0]
                session = self.find_session()
                if session is None:
                    return
                gain_db = -math.inf if session.silenced() else 0.0

    ### macOS ###

    def run_mac(self):
        # The last problem logged, so one that repeats is logged once
        last_problem = None
        while True:
            if not self.enabled:
                time.sleep(0.5)
                continue
            try:
                process = mac_audio.own_process_object()
                if process is None:
                    # Nothing played yet
                    if last_problem != "no process":
                        self.logger.log.debug("VU meter: CoreAudio doesn't know this process yet")
                    last_problem = "no process"
                    time.sleep(0.5)
                    continue
                tap = mac_audio.Tap(process, log=lambda step: self.logger.log.debug(f"VU meter: {step}"))
            except Exception as e:
                problem = describe(e)
                if problem != last_problem:
                    self.logger.log.warning(f"VU meter: {problem}")
                last_problem = problem
                time.sleep(2)
                continue
            last_problem = None
            self.logger.log.debug(
                f"Recording our own audio for the VU meter: {tap.format.sample_rate:.0f} Hz, "
                f"{tap.format.channels_per_frame} channels, {'' if tap.interleaved else 'not '}interleaved"
            )
            try:
                self.meter_tap(tap)
                if not self.available:
                    return
            except Exception:
                self.logger.log.exception("VU meter recording failed")
                time.sleep(1)
            finally:
                tap.close()

    def meter_tap(self, tap):
        # Shows the tap's levels until the meter is turned off or the output device changes
        chunk_frames = max(1, round(tap.format.sample_rate * CHUNK_FRAMES / RATE))
        channels = tap.format.channels_per_frame
        pending = [array.array("f"), array.array("f")]
        checked = time.time()
        # For the debug log and the silence warning: buffers and the loudest sample in the last
        # second, and whether any sound has come at all
        buffers = 0
        loudest = 0.0
        heard = False
        started = time.time()
        while self.enabled:
            if time.time() - checked > 1:
                checked = time.time()
                self.logger.log.debug(f"VU meter: {buffers} buffers in the last second, loudest sample {loudest:.4f}")
                heard = heard or loudest > 0
                if not heard and buffers and self.volume > 0 and checked - started > 5:
                    # Only silence since the start: macOS gives that when recording isn't allowed.
                    # Allowing it later takes a restart of the player.
                    self.logger.log.warning("VU meter: the recording is all silence. Is recording audio allowed?")
                    self.missing = "VU meter needs permission to record audio"
                    self.available = False
                    return
                buffers = 0
                loudest = 0.0
                # The aggregate device is tied to the output device, so start again on a new one
                if mac_audio.default_output_device() != tap.output_device:
                    self.logger.log.info("The audio output device changed. Starting the VU meter again.")
                    return
            try:
                chunk = tap.chunks.popleft()
            except IndexError:
                time.sleep(0.01)
                continue
            if tap.interleaved:
                samples = array.array("f")
                samples.frombytes(chunk[0])
                left = samples[0::channels]
                right = samples[1::channels] if channels > 1 else left
            else:
                left = array.array("f")
                left.frombytes(chunk[0])
                right = left
                if len(chunk) > 1:
                    right = array.array("f")
                    right.frombytes(chunk[1])
            buffers += 1
            if self.logger.log.isEnabledFor(logging.DEBUG) or not heard:
                loudest = max(loudest, max(map(abs, left), default=0.0), max(map(abs, right), default=0.0))
            pending[0].extend(left)
            pending[1].extend(right)
            while len(pending[0]) >= chunk_frames and len(pending[1]) >= chunk_frames:
                levels = [self.to_db(self.rms(channel[:chunk_frames])) for channel in pending]
                for channel in pending:
                    del channel[:chunk_frames]
                self.update(levels, self.mac_gain_db())

    def mac_gain_db(self):
        # VLC on macOS turns its volume into a gain of (volume / 100) cubed, and the tap records the
        # sound after that
        if self.volume <= 0:
            return -math.inf
        return 60 * math.log10(self.volume / 100)

    ### All platforms ###

    def update(self, levels_db, gain_db):
        # levels_db: [left, right] levels as measured, after the volume (gain_db) was applied
        now = time.time()
        elapsed = min(0.2, now - self.updated)
        for i, measured in enumerate(levels_db):
            if math.isinf(gain_db):
                # Muted. There is nothing to measure.
                level = FLOOR_DB
            else:
                level = measured - gain_db

            # The bar follows the average level: jumps up fast, falls slowly
            self.levels[i] = max(level, self.levels[i] - DECAY_DB_PER_SECOND * elapsed)
            self.levels[i] = min(CEILING_DB, max(FLOOR_DB, self.levels[i]))

            # The peak marker remembers the highest point the bar reached. It holds for a moment, then falls.
            if self.levels[i] >= self.peaks[i]:
                self.peaks[i] = self.levels[i]
                self.peak_times[i] = now
            elif now - self.peak_times[i] > PEAK_HOLD_SECONDS:
                self.peaks[i] = max(self.levels[i], self.peaks[i] - DECAY_DB_PER_SECOND * elapsed)
        self.updated = now

    def rms(self, samples):
        # The average level
        return math.sqrt(sum(v * v for v in samples) / len(samples))

    def to_db(self, value):
        return 20 * math.log10(value) if value > 0 else -math.inf
