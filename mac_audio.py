# Records the player's own audio on macOS, for the VU meter.
#
# macOS 14.2 and newer can "tap" the sound one process plays. We tap our own process (VLC plays
# inside it), put the tap in a private aggregate device, and read the device's input. The sound
# still plays as before. The first time, macOS may ask to allow the terminal to record audio.
#
# This talks to CoreAudio and the Objective-C runtime through ctypes, so it needs no extra packages.
import collections
import ctypes
import os
import struct
from ctypes import POINTER, byref, c_bool, c_char_p, c_double, c_int32, c_long, c_uint32, c_void_p

_core_audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
_cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")

# Taps came in macOS 14.2. On older versions the functions are missing.
SUPPORTED = hasattr(_core_audio, "AudioHardwareCreateProcessTap")


def _code(text):
    # CoreAudio names its constants with four letters
    return struct.unpack(">I", text.encode())[0]


SYSTEM_OBJECT = 1
SCOPE_GLOBAL = _code("glob")
ELEMENT_MAIN = 0
PID_TO_PROCESS = _code("id2p")
DEFAULT_OUTPUT_DEVICE = _code("dOut")
DEVICE_UID = _code("uid ")
TAP_UID = _code("tuid")
TAP_FORMAT = _code("tfmt")
FORMAT_LINEAR_PCM = _code("lpcm")
FLAG_FLOAT = 1
FLAG_NON_INTERLEAVED = 1 << 5
UTF8 = 0x08000100
CF_NUMBER_SINT32 = 3


class PropertyAddress(ctypes.Structure):
    _fields_ = [("selector", c_uint32), ("scope", c_uint32), ("element", c_uint32)]


class StreamFormat(ctypes.Structure):
    # AudioStreamBasicDescription
    _fields_ = [
        ("sample_rate", c_double),
        ("format_id", c_uint32),
        ("format_flags", c_uint32),
        ("bytes_per_packet", c_uint32),
        ("frames_per_packet", c_uint32),
        ("bytes_per_frame", c_uint32),
        ("channels_per_frame", c_uint32),
        ("bits_per_channel", c_uint32),
        ("reserved", c_uint32),
    ]


class AudioBuffer(ctypes.Structure):
    _fields_ = [("channels", c_uint32), ("size", c_uint32), ("data", c_void_p)]


class AudioBufferList(ctypes.Structure):
    # The list really has `count` buffers, not just one
    _fields_ = [("count", c_uint32), ("buffers", AudioBuffer * 1)]


IOProc = ctypes.CFUNCTYPE(
    c_int32, c_uint32, c_void_p, POINTER(AudioBufferList), c_void_p, c_void_p, c_void_p, c_void_p
)

_core_audio.AudioObjectGetPropertyData.argtypes = [
    c_uint32, POINTER(PropertyAddress), c_uint32, c_void_p, POINTER(c_uint32), c_void_p
]
_core_audio.AudioObjectGetPropertyData.restype = c_int32
_core_audio.AudioHardwareCreateAggregateDevice.argtypes = [c_void_p, POINTER(c_uint32)]
_core_audio.AudioHardwareCreateAggregateDevice.restype = c_int32
_core_audio.AudioHardwareDestroyAggregateDevice.argtypes = [c_uint32]
_core_audio.AudioHardwareDestroyAggregateDevice.restype = c_int32
_core_audio.AudioDeviceCreateIOProcID.argtypes = [c_uint32, IOProc, c_void_p, POINTER(c_void_p)]
_core_audio.AudioDeviceCreateIOProcID.restype = c_int32
_core_audio.AudioDeviceDestroyIOProcID.argtypes = [c_uint32, c_void_p]
_core_audio.AudioDeviceDestroyIOProcID.restype = c_int32
_core_audio.AudioDeviceStart.argtypes = [c_uint32, c_void_p]
_core_audio.AudioDeviceStart.restype = c_int32
_core_audio.AudioDeviceStop.argtypes = [c_uint32, c_void_p]
_core_audio.AudioDeviceStop.restype = c_int32
if SUPPORTED:
    _core_audio.AudioHardwareCreateProcessTap.argtypes = [c_void_p, POINTER(c_uint32)]
    _core_audio.AudioHardwareCreateProcessTap.restype = c_int32
    _core_audio.AudioHardwareDestroyProcessTap.argtypes = [c_uint32]
    _core_audio.AudioHardwareDestroyProcessTap.restype = c_int32

_cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
_cf.CFStringCreateWithCString.restype = c_void_p
_cf.CFStringGetCString.argtypes = [c_void_p, c_char_p, c_long, c_uint32]
_cf.CFStringGetCString.restype = c_bool
_cf.CFNumberCreate.argtypes = [c_void_p, c_long, c_void_p]
_cf.CFNumberCreate.restype = c_void_p
_cf.CFArrayCreate.argtypes = [c_void_p, POINTER(c_void_p), c_long, c_void_p]
_cf.CFArrayCreate.restype = c_void_p
_cf.CFDictionaryCreate.argtypes = [c_void_p, POINTER(c_void_p), POINTER(c_void_p), c_long, c_void_p, c_void_p]
_cf.CFDictionaryCreate.restype = c_void_p
_cf.CFRelease.argtypes = [c_void_p]
_cf.CFRelease.restype = None

_objc.objc_getClass.argtypes = [c_char_p]
_objc.objc_getClass.restype = c_void_p
_objc.sel_registerName.argtypes = [c_char_p]
_objc.sel_registerName.restype = c_void_p


class CoreAudioError(Exception):
    pass


def _check(status, what):
    if status != 0:
        # Errors are often four letters too
        letters = struct.pack(">i", status)
        name = letters.decode() if all(32 <= b < 127 for b in letters) else str(status)
        raise CoreAudioError(f"{what} failed ({name})")


def _send(obj, selector, *args, restype=c_void_p, argtypes=()):
    # Calls an Objective-C method
    function = ctypes.cast(_objc.objc_msgSend, ctypes.CFUNCTYPE(restype, c_void_p, c_void_p, *argtypes))
    return function(obj, _objc.sel_registerName(selector.encode()), *args)


# Building Core Foundation values. Each returns a new value that must be released.


def _string(text):
    return _cf.CFStringCreateWithCString(None, text.encode(), UTF8)


def _number(value):
    value = c_int32(value)
    return _cf.CFNumberCreate(None, CF_NUMBER_SINT32, byref(value))


def _array(items):
    values = (c_void_p * len(items))(*items)
    callbacks = ctypes.addressof(c_void_p.in_dll(_cf, "kCFTypeArrayCallBacks"))
    return _cf.CFArrayCreate(None, values, len(items), callbacks)


def _dictionary(pairs):
    keys = [_string(key) for key in pairs]
    try:
        key_array = (c_void_p * len(keys))(*keys)
        value_array = (c_void_p * len(pairs))(*pairs.values())
        key_callbacks = ctypes.addressof(c_void_p.in_dll(_cf, "kCFTypeDictionaryKeyCallBacks"))
        value_callbacks = ctypes.addressof(c_void_p.in_dll(_cf, "kCFTypeDictionaryValueCallBacks"))
        return _cf.CFDictionaryCreate(None, key_array, value_array, len(keys), key_callbacks, value_callbacks)
    finally:
        for key in keys:
            _cf.CFRelease(key)


def _python_string(cf_string):
    buffer = ctypes.create_string_buffer(1024)
    if not _cf.CFStringGetCString(cf_string, buffer, len(buffer), UTF8):
        raise CoreAudioError("Could not read a name")
    return buffer.value.decode()


def _get(obj, selector, out, qualifier=None):
    address = PropertyAddress(selector, SCOPE_GLOBAL, ELEMENT_MAIN)
    size = c_uint32(ctypes.sizeof(out))
    qualifier_size = ctypes.sizeof(qualifier) if qualifier is not None else 0
    qualifier_pointer = byref(qualifier) if qualifier is not None else None
    status = _core_audio.AudioObjectGetPropertyData(
        obj, byref(address), qualifier_size, qualifier_pointer, byref(size), byref(out)
    )
    _check(status, f"Reading property {struct.pack('>I', selector).decode()!r}")
    return out


def _get_string(obj, selector):
    value = _get(obj, selector, c_void_p())
    try:
        return _python_string(value)
    finally:
        _cf.CFRelease(value)


def own_process_object():
    # CoreAudio's object for this process, or None until the process has played sound
    found = _get(SYSTEM_OBJECT, PID_TO_PROCESS, c_uint32(), qualifier=c_int32(os.getpid())).value
    return found or None


def default_output_device():
    # The device sound goes to now, or None if there is none
    return _get(SYSTEM_OBJECT, DEFAULT_OUTPUT_DEVICE, c_uint32()).value or None


class Tap:
    # Records what one process plays. Call close() when done. Chunks of audio, as raw bytes, wait
    # in `chunks`. `format` tells what they are.

    def __init__(self, process, log=lambda message: None):
        # log is called with each step, for the debug log
        self.log = log
        self.tap = None
        self.device = None
        self.proc_id = None
        self.chunks = collections.deque(maxlen=200)
        # Kept here so ctypes doesn't free the callback while CoreAudio uses it
        self._callback = IOProc(self._on_audio)
        self.output_device = default_output_device()
        try:
            self._create(process)
        except Exception:
            self.close()
            raise

    def _create(self, process):
        description_class = _objc.objc_getClass(b"CATapDescription")
        if not description_class:
            raise CoreAudioError("CATapDescription is missing")
        number = _number(process)
        processes = _array([number])
        _cf.CFRelease(number)
        description = _send(description_class, "alloc")
        description = _send(description, "initStereoMixdownOfProcesses:", processes, argtypes=(c_void_p,))
        _cf.CFRelease(processes)
        if not description:
            raise CoreAudioError("Could not describe the tap")
        try:
            # Only this process sees the tap
            _send(description, "setPrivate:", True, restype=None, argtypes=(c_bool,))
            name = _string("Nightride VU meter")
            _send(description, "setName:", name, restype=None, argtypes=(c_void_p,))
            _cf.CFRelease(name)
            tap = c_uint32()
            self.log("Creating the tap")
            _check(_core_audio.AudioHardwareCreateProcessTap(description, byref(tap)), "Creating the tap")
            self.tap = tap.value
        finally:
            _send(description, "release", restype=None)

        self.format = _get(self.tap, TAP_FORMAT, StreamFormat())
        if self.format.format_id != FORMAT_LINEAR_PCM or not self.format.format_flags & FLAG_FLOAT:
            raise CoreAudioError("The tap's audio isn't in floating point numbers")
        self.interleaved = not self.format.format_flags & FLAG_NON_INTERLEAVED

        # The tap is read through a private aggregate device, clocked by the output device
        tap_uid = _get_string(self.tap, TAP_UID)
        values = []

        def keep(value):
            values.append(value)
            return value

        try:
            tap_entry = keep(_dictionary({"uid": keep(_string(tap_uid)), "drift": keep(_number(1))}))
            pairs = {
                "name": keep(_string("Nightride VU meter")),
                "uid": keep(_string(f"nightride-vu-meter-{os.getpid()}-{tap_uid}")),
                "private": keep(_number(1)),
                "stacked": keep(_number(0)),
                "tapautostart": keep(_number(1)),
                "taps": keep(_array([tap_entry])),
            }
            if self.output_device:
                output_uid = _get_string(self.output_device, DEVICE_UID)
                pairs["master"] = keep(_string(output_uid))
                sub_device = keep(_dictionary({"uid": keep(_string(output_uid))}))
                pairs["subdevices"] = keep(_array([sub_device]))
            description = _dictionary(pairs)
        finally:
            for value in values:
                _cf.CFRelease(value)
        self.log("Creating the aggregate device")
        try:
            device = c_uint32()
            status = _core_audio.AudioHardwareCreateAggregateDevice(description, byref(device))
            _check(status, "Creating the aggregate device")
            self.device = device.value
        finally:
            _cf.CFRelease(description)

        self.log("Starting recording")
        proc_id = c_void_p()
        _check(
            _core_audio.AudioDeviceCreateIOProcID(self.device, self._callback, None, byref(proc_id)),
            "Setting up recording",
        )
        self.proc_id = proc_id
        _check(_core_audio.AudioDeviceStart(self.device, self.proc_id), "Starting recording")

    def _on_audio(self, device, now, input_data, input_time, output_data, output_time, client_data):
        # Runs on CoreAudio's own thread, so it only copies the audio. The tap's buffers come
        # after any of the output device's own inputs, so they are the last ones.
        try:
            buffers = input_data.contents
            count = buffers.count
            wanted = 1 if self.interleaved else self.format.channels_per_frame
            if count < wanted:
                return 0
            first = ctypes.cast(ctypes.addressof(buffers.buffers), POINTER(AudioBuffer))
            ours = [first[i] for i in range(count - wanted, count)]
            if any(not buffer.data for buffer in ours):
                return 0
            self.chunks.append([ctypes.string_at(buffer.data, buffer.size) for buffer in ours])
        except Exception:
            pass
        return 0

    def close(self):
        if self.device is not None:
            if self.proc_id is not None:
                _core_audio.AudioDeviceStop(self.device, self.proc_id)
                _core_audio.AudioDeviceDestroyIOProcID(self.device, self.proc_id)
            _core_audio.AudioHardwareDestroyAggregateDevice(self.device)
            self.device = None
        if self.tap is not None:
            _core_audio.AudioHardwareDestroyProcessTap(self.tap)
            self.tap = None
