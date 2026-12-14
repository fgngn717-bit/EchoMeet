import base64

import numpy as np

from echomeet.sources.esp32_speech import SpeechSegments, parse_audio, parse_direction


def test_board_protocol_preserves_audio_and_converts_direction():
    pcm = np.arange(-128, 128, dtype="<i2")
    payload = b"AUDIO1 18 " + base64.b64encode(pcm.tobytes())
    sequence, samples = parse_audio(payload)

    assert sequence == 18
    np.testing.assert_array_equal(samples * 32768, pcm)
    assert parse_audio(payload[:-4]) is None
    assert parse_audio(b"I (1312) mic: ready") is None

    direction = parse_direction(b"    1387 ms | az +18 el +0 | conf 72% res 0 mm | OK 1/1 | rms -25 -32 | yaw +0")
    assert direction.valid
    assert direction.azimuth_deg == -18
    assert direction.reliability == 0.72
    assert direction.mirror_azimuth_array_deg is None
    invalid = parse_direction(b"1387 ms | az +0 el +0 | conf 0% res 0 mm | -- 0/1")
    assert not invalid.valid


def test_board_protocol_converts_both_front_and_back_candidates():
    line = "1387 ms | az -23 el +0 | conf 72% res 0 mm | OK 1/1 | rms -25 -32 | yaw +0 | 镜像 +203"
    payload = parse_direction(line.encode("utf-8"))
    assert payload.azimuth_array_deg == 23
    assert payload.mirror_azimuth_array_deg == 157


def test_board_stereo_audio_preserves_two_synchronized_channels():
    left = np.arange(256, dtype="<i2")
    right = np.roll(left, 3) - 900
    stereo = np.column_stack((left, right)).astype("<i2")
    line = b"AUDIO2 19 " + base64.b64encode(stereo.tobytes())

    sequence, samples = parse_audio(line)
    assert sequence == 19
    np.testing.assert_array_equal(samples * 32768, stereo)
    assert parse_audio(line.replace(b"AUDIO2", b"AUDIO1")) is None


def test_speech_segment_ignores_dc_and_finishes_after_a_pause():
    segmenter = SpeechSegments(16_000, 256)
    quiet = np.full(256, 0.2, dtype=np.float32)
    voice = quiet + (np.sin(np.arange(256)) * 0.05).astype(np.float32)

    for _ in range(60):
        assert segmenter.push(quiet) is None
    for _ in range(24):
        assert segmenter.push(voice) is None
    captures = [capture for _ in range(42) if (capture := segmenter.push(quiet)) is not None]
    assert len(captures) == 1
    assert np.max(np.abs(captures[0])) < 0.06


def test_speech_segment_accepts_quiet_speech_above_room_background():
    segmenter = SpeechSegments(16_000, 256)
    background = (0.004 * np.sin(np.arange(256))).astype(np.float32)
    soft_voice = background * 1.5

    for _ in range(60):
        assert segmenter.push(background) is None
    for _ in range(35):
        assert segmenter.push(soft_voice) is None
    captures = [capture for _ in range(45) if (capture := segmenter.push(background)) is not None]
    assert len(captures) == 1
