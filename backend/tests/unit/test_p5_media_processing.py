import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from app.core.config import Settings
from app.modules.ai_pipeline.interfaces import PermanentTaskError, TransientTaskError
from app.modules.ai_pipeline.media import (
    MediaProcessorService,
    S3MediaStorageAdapter,
    load_prepared_manifest,
    sniff_media_format,
)
from app.shared.storage.s3_client import S3StorageService
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError


def _wav_bytes(byte_len: int = 4096) -> bytes:
    header = b"RIFF" + (byte_len - 8).to_bytes(4, "little") + b"WAVEfmt "
    return header + (b"\x00" * max(byte_len - len(header), 0))


class _FakeS3Client:
    def __init__(
        self,
        objects: dict[tuple[str, str], bytes] | None = None,
        fail: bool = False,
    ) -> None:
        self.objects = objects or {}
        self.fail = fail

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        if self.fail:
            raise BotoCoreError()
        key = (Bucket, Key)
        if key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                "GetObject",
            )
        return {"Body": io.BytesIO(self.objects[key])}


def test_sniff_media_format_valid_and_disguised_files() -> None:
    assert sniff_media_format(b"RIFF\x24\x00\x00\x00WAVEfmt ") == "wav"
    assert sniff_media_format(b"ID3\x04\x00\x00") == "mp3"
    assert sniff_media_format(b"\xff\xfb\x90\x00") == "mp3"
    assert sniff_media_format(b"OggS\x00\x02") == "ogg"
    assert sniff_media_format(b"fLaC\x00\x00") == "flac"
    assert sniff_media_format(b"\x1a\x45\xdf\xa3\x93\x42") == "ebml"
    assert sniff_media_format(b"\x00\x00\x00\x18ftypisom") == "isobmff"

    assert sniff_media_format(b"<!DOCTYPE html><html>fake</html>") is None
    assert sniff_media_format(b"%PDF-1.7\n") is None
    assert sniff_media_format(b"MZ\x90\x00") is None
    assert sniff_media_format(b"") is None


def test_whisper_chunk_threshold_validation() -> None:
    cfg = Settings(_env_file=None, whisper_max_chunk_bytes=12 * 1024 * 1024)
    assert cfg.whisper_max_chunk_bytes == 12 * 1024 * 1024

    with pytest.raises(ValidationError, match="WHISPER_MAX_CHUNK_BYTES"):
        Settings(_env_file=None, whisper_max_chunk_bytes=26 * 1024 * 1024)

    with pytest.raises(ValidationError, match="WHISPER_MAX_CHUNK_BYTES"):
        Settings(_env_file=None, whisper_max_chunk_bytes=512)


def test_s3_media_storage_adapter_download_and_errors(tmp_path: Path) -> None:
    cfg = Settings(_env_file=None, max_interview_upload_bytes=2048, ai_max_temp_bytes=2048)
    fake_client = _FakeS3Client({("bkt", "interviews/demo.wav"): _wav_bytes(1024)})
    adapter = S3MediaStorageAdapter(
        storage=S3StorageService(settings=cfg, client=fake_client),  # type: ignore[arg-type]
        settings=cfg,
    )

    dest = tmp_path / "source_media"
    downloaded = adapter.download_media(
        s3_bucket="bkt",
        s3_key="interviews/demo.wav",
        dest_path=str(dest),
    )
    assert downloaded.endswith(".wav")
    assert Path(downloaded).read_bytes()[:4] == b"RIFF"

    with pytest.raises(PermanentTaskError, match="does not exist"):
        adapter.download_media(
            s3_bucket="bkt",
            s3_key="missing.wav",
            dest_path=str(tmp_path / "missing"),
        )

    fake_client.objects[("bkt", "big.wav")] = _wav_bytes(4096)
    oversized_dest = tmp_path / "big_media"
    with pytest.raises(PermanentTaskError, match="exceeds limit"):
        adapter.download_media(
            s3_bucket="bkt",
            s3_key="big.wav",
            dest_path=str(oversized_dest),
        )
    assert not (tmp_path / "big_media.wav").exists()

    failing_adapter = S3MediaStorageAdapter(
        storage=S3StorageService(settings=cfg, client=_FakeS3Client(fail=True)),  # type: ignore[arg-type]
        settings=cfg,
    )
    with pytest.raises(TransientTaskError):
        failing_adapter.download_media(
            s3_bucket="bkt",
            s3_key="interviews/demo.wav",
            dest_path=str(tmp_path / "retry"),
        )


def test_validate_and_probe_rejects_disguised_corrupted_zero_duration_and_no_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = Settings(_env_file=None, ai_max_media_duration_seconds=600)
    processor = MediaProcessorService(settings=cfg)

    disguised = tmp_path / "evil.mp3"
    disguised.write_bytes(b"<html>not an mp3</html>")
    with pytest.raises(PermanentTaskError, match="header"):
        processor.validate_and_probe(disguised)

    valid_mp4 = tmp_path / "clip.mp4"
    valid_mp4.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 512)

    def _no_audio_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert _kwargs.get("shell") is False
        assert _kwargs.get("timeout") == cfg.ffprobe_timeout_seconds
        payload = {
            "streams": [{"codec_type": "video"}],
            "format": {"duration": "12.5", "format_name": "mp4"},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", _no_audio_run)
    with pytest.raises(PermanentTaskError, match="no audio stream"):
        processor.validate_and_probe(valid_mp4)

    def _zero_dur_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        payload = {
            "streams": [
                {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2}
            ],
            "format": {"duration": "0.0", "format_name": "mp4"},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", _zero_dur_run)
    with pytest.raises(PermanentTaskError, match="greater than zero"):
        processor.validate_and_probe(valid_mp4)

    def _too_long_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        payload = {
            "streams": [{"codec_type": "audio", "codec_name": "aac"}],
            "format": {"duration": "999.0", "format_name": "mp4"},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", _too_long_run)
    with pytest.raises(PermanentTaskError, match="exceeds maximum"):
        processor.validate_and_probe(valid_mp4)

    def _timeout_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)

    monkeypatch.setattr(subprocess, "run", _timeout_run)
    with pytest.raises(TransientTaskError, match="timed out"):
        processor.validate_and_probe(valid_mp4)


def test_prepare_audio_video_extraction_chunking_and_failure_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = Settings(
        _env_file=None,
        whisper_max_chunk_bytes=160_000,
        whisper_chunk_overlap_seconds=1.0,
        ai_max_temp_bytes=10 * 1024 * 1024,
    )
    processor = MediaProcessorService(settings=cfg)

    source_video = tmp_path / "interview.mp4"
    source_video.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 1024)
    work_dir = tmp_path / "job_work"

    def _fake_media_tools(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert _kwargs.get("shell") is False
        exe = cmd[0]
        target_arg = cmd[-1]
        if exe == cfg.ffprobe_path:
            is_wav = target_arg.endswith(".wav")
            audio_stream = {
                "codec_type": "audio",
                "codec_name": "pcm_s16le" if is_wav else "aac",
                "sample_rate": "16000",
                "channels": 1,
            }
            streams = [audio_stream] + ([] if is_wav else [{"codec_type": "video"}])
            payload = {
                "streams": streams,
                "format": {"duration": "10.0", "format_name": "wav" if is_wav else "mov,mp4"},
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

        out_file = Path(target_arg)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if "chunks" in str(out_file):
            out_file.write_bytes(_wav_bytes(110_000))
        else:
            out_file.write_bytes(_wav_bytes(320_000))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_media_tools)

    audio_path = processor.extract_audio(media_path=str(source_video), work_dir=str(work_dir))
    manifest = load_prepared_manifest(audio_path)
    assert manifest is not None
    assert manifest.duration_seconds == 10.0
    assert len(manifest.chunks) >= 3
    assert manifest.chunks[0].start_seconds == 0.0
    assert manifest.chunks[0].overlap_before_seconds == 0.0
    assert manifest.chunks[1].overlap_before_seconds == 1.0
    for chunk in manifest.chunks:
        assert chunk.size_bytes <= cfg.whisper_max_chunk_bytes
        assert Path(chunk.file_path).is_file()

    fail_work = tmp_path / "fail_work"

    def _fail_on_second_chunk(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == cfg.ffmpeg_path and "chunk_0001" in cmd[-1]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="broken pipe")
        return _fake_media_tools(cmd, **_kwargs)

    monkeypatch.setattr(subprocess, "run", _fail_on_second_chunk)
    with pytest.raises(PermanentTaskError, match="chunking failed"):
        processor.prepare_audio(media_path=str(source_video), work_dir=str(fail_work))
    assert not (fail_work / "audio_16k_mono.wav").exists()
    assert not (fail_work / "chunks").exists()
    assert not (fail_work / "prepared_audio_manifest.json").exists()
