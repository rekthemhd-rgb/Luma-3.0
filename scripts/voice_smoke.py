import argparse
import asyncio
import base64
import json
import wave

import websockets


def _read_wav(path: str) -> tuple[bytes, int, int]:
    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    return frames, sample_rate, channels


async def run(voice_url: str, device_token: str, wav_path: str):
    audio_bytes, sample_rate, channels = _read_wav(wav_path)
    frame_size = int(sample_rate * channels * 2 * 0.02)
    async with websockets.connect(voice_url) as ws:
        await ws.send(json.dumps({"v": 1, "type": "WAKE", "text": "Jarvis", "device_token": device_token}))
        for i in range(0, len(audio_bytes), frame_size):
            chunk = audio_bytes[i : i + frame_size]
            payload = {
                "v": 1,
                "type": "AUDIO_FRAME",
                "audio_format": "pcm_s16le",
                "sample_rate_hz": sample_rate,
                "channels": channels,
                "frame_ms": 20,
                "data_base64": base64.b64encode(chunk).decode("ascii"),
            }
            await ws.send(json.dumps(payload))
            await asyncio.sleep(0.02)
        # read a few replies
        for _ in range(30):
            msg = await ws.recv()
            print(msg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice-url", required=True)
    parser.add_argument("--device-token", required=True)
    parser.add_argument("--wav", required=True, help="16kHz mono WAV file")
    args = parser.parse_args()
    asyncio.run(run(args.voice_url, args.device_token, args.wav))
