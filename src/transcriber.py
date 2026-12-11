import os
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import imageio_ffmpeg
import torch
from faster_whisper import WhisperModel


@dataclass
class TranscriptSegment:
    """Representa un segmento transcrito con marcas de tiempo en segundos."""

    start: float
    end: float
    text: str


def format_timestamp_srt(seconds: float) -> str:
    """Formatea segundos a formato estándar SRT (HH:MM:SS,mmm)."""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_timestamp_mmss(seconds: float) -> str:
    """Formatea segundos a formato legible [MM:SS] o [HH:MM:SS]."""
    total_secs = max(0, int(seconds))
    hours, rem = divmod(total_secs, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def extract_key_segments(segments: List[TranscriptSegment], top_k: int = 5) -> List[TranscriptSegment]:
    """Selecciona los segmentos más sustanciales (por densidad de palabras y duración)."""
    substantive = [s for s in segments if len(s.text.split()) >= 6]
    if not substantive:
        substantive = [s for s in segments if s.text.strip()]
    ranked = sorted(
        substantive,
        key=lambda s: (len(s.text.split()), s.end - s.start),
        reverse=True,
    )
    top = ranked[:top_k]
    return sorted(top, key=lambda s: s.start)


class MediaTranscriber:
    """Transcriptor local de audio y video basado en faster-whisper (CTranslate2/PyTorch)."""

    MODEL_SIZES = ["turbo", "large-v3", "medium", "small", "base"]

    def __init__(self) -> None:
        self._model: Optional[WhisperModel] = None
        self._loaded_model_size: Optional[str] = None

    def _get_model(self, model_size: str = "turbo") -> WhisperModel:
        if self._model is not None and self._loaded_model_size == model_size:
            return self._model

        use_cuda = torch.cuda.is_available() and os.environ.get("FORCE_CPU", "0") != "1"
        if use_cuda:
            try:
                self._model = WhisperModel(model_size, device="cuda", compute_type="float16")
                self._loaded_model_size = model_size
                return self._model
            except Exception:
                pass

        self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
        self._loaded_model_size = model_size
        return self._model

    def _extract_audio_wav(self, input_path: str, wav_path: str) -> None:
        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run(
            [
                ffmpeg_path,
                "-y",
                "-i",
                input_path,
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-acodec",
                "pcm_s16le",
                wav_path,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def transcribe_file(
        self,
        input_path: str,
        output_dir: Optional[str] = None,
        model_size: str = "turbo",
        language: Optional[str] = "es",
        generate_srt: bool = True,
        generate_txt: bool = True,
        progress_callback: Optional[Callable[[float, float], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, object]:
        """Transcribe un archivo multimedia a SRT y texto con marcas de tiempo."""
        base_name = os.path.basename(input_path)
        for suffix in (".m4a.mp4",):
            if base_name.lower().endswith(suffix):
                stem = base_name[: -len(suffix)]
                break
        else:
            stem = os.path.splitext(base_name)[0]

        target_dir = output_dir or os.path.dirname(input_path)
        os.makedirs(target_dir, exist_ok=True)

        fd, temp_wav = tempfile.mkstemp(suffix=".wav", prefix="whisper_")
        os.close(fd)

        segments_out: List[TranscriptSegment] = []
        try:
            self._extract_audio_wav(input_path, temp_wav)
            model = self._get_model(model_size=model_size)
            lang_arg = None if not language or language == "auto" else language
            raw_segments, info = model.transcribe(
                temp_wav,
                language=lang_arg,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
            )
            total_duration = info.duration or 1.0

            for seg in raw_segments:
                if cancel_check and cancel_check():
                    raise InterruptedError("Transcripción cancelada por el usuario.")
                text = seg.text.strip()
                if text:
                    segments_out.append(TranscriptSegment(start=seg.start, end=seg.end, text=text))
                if progress_callback:
                    progress_callback(min(seg.end, total_duration), total_duration)
        finally:
            if os.path.exists(temp_wav):
                os.remove(temp_wav)

        srt_path: Optional[str] = None
        txt_path: Optional[str] = None

        if generate_srt:
            srt_path = os.path.join(target_dir, f"{stem}.srt")
            with open(srt_path, "w", encoding="utf-8") as f:
                for idx, seg in enumerate(segments_out, 1):
                    f.write(
                        f"{idx}\n"
                        f"{format_timestamp_srt(seg.start)} --> {format_timestamp_srt(seg.end)}\n"
                        f"{seg.text}\n\n"
                    )

        if generate_txt:
            txt_path = os.path.join(target_dir, f"{stem}_transcripcion.md")
            highlights = extract_key_segments(segments_out)
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(f"# Transcripción: {base_name}\n\n")
                if highlights:
                    f.write("## Puntos clave destacados\n")
                    for seg in highlights:
                        f.write(
                            f"- **[{format_timestamp_mmss(seg.start)} - {format_timestamp_mmss(seg.end)}]** {seg.text}\n"
                        )
                    f.write("\n")
                f.write("## Transcripción completa\n")
                for seg in segments_out:
                    f.write(
                        f"- `[{format_timestamp_mmss(seg.start)} - {format_timestamp_mmss(seg.end)}]` {seg.text}\n"
                    )

        return {
            "srt_path": srt_path,
            "txt_path": txt_path,
            "segments": segments_out,
            "full_text": " ".join(s.text for s in segments_out),
        }
