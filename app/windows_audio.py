"""Windows microphone helper. Only signed 16 kHz mono PCM goes to stdout."""
import sys
import threading

import sounddevice as sd


def inputs():
    result = [("System default", "")]
    try:
        hosts = sd.query_hostapis()
        for i, device in enumerate(sd.query_devices()):
            if device["max_input_channels"] and hosts[device["hostapi"]]["name"] == "Windows WASAPI":
                result.append((device["name"], str(i)))
    except sd.PortAudioError:
        pass
    return result


def record(device, stop, output):
    import numpy as np
    import soxr

    info = sd.query_devices(device, "input")
    rate = int(info["default_samplerate"])
    channels = min(2, info["max_input_channels"])
    converter = soxr.ResampleStream(rate, 16000, 1, dtype="float32")
    with sd.InputStream(device=device, channels=channels, samplerate=rate, dtype="float32") as stream:
        while True:
            frames, overflow = stream.read(rate // 20)
            if overflow:
                raise RuntimeError("Microphone input overflow")
            last = stop.is_set()
            samples = converter.resample_chunk(frames.mean(axis=1), last=last)
            output.write((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
            output.flush()
            if last:
                break


if __name__ == "__main__":
    stop = threading.Event()

    def wait_for_stop():
        sys.stdin.buffer.read(1)
        stop.set()

    threading.Thread(target=wait_for_stop, daemon=True).start()
    record(int(sys.argv[1]) if sys.argv[1] else None, stop, sys.stdout.buffer)
