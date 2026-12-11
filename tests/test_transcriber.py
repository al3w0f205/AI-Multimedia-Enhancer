import os
from unittest.mock import MagicMock, patch

from src.transcriber import (
    MediaTranscriber,
    TranscriptSegment,
    extract_key_segments,
    format_timestamp_mmss,
    format_timestamp_srt,
)


def test_timestamp_formatting():
    assert format_timestamp_srt(0.0) == "00:00:00,000"
    assert format_timestamp_srt(65.432) == "00:01:05,432"
    assert format_timestamp_mmss(65.4) == "01:05"
    assert format_timestamp_mmss(3661.0) == "01:01:01"


def test_extract_key_segments():
    segs = [
        TranscriptSegment(0.0, 1.0, "Hola"),
        TranscriptSegment(2.0, 10.0, "Esta es una respuesta bastante completa sobre la experiencia en la universidad y el proyecto"),
        TranscriptSegment(11.0, 12.0, "Sí claro"),
        TranscriptSegment(13.0, 19.0, "Considero que el campus tiene muy buenas áreas verdes y espacios para estudiar"),
    ]
    top = extract_key_segments(segs, top_k=2)
    assert len(top) == 2
    assert top[0].start == 2.0
    assert top[1].start == 13.0


@patch("src.transcriber.MediaTranscriber._extract_audio_wav")
@patch("src.transcriber.MediaTranscriber._get_model")
def test_transcribe_file_generates_srt_and_md(mock_get_model, mock_extract, tmp_path):
    seg1 = MagicMock(start=0.0, end=4.2, text="Me gusta mucho el campus porque es muy amplio.")
    seg2 = MagicMock(start=4.5, end=8.0, text="También las instalaciones tecnológicas ayudan bastante.")
    mock_model = MagicMock()
    mock_model.transcribe.return_value = ([seg1, seg2], MagicMock(duration=8.0))
    mock_get_model.return_value = mock_model

    transcriber = MediaTranscriber()
    result = transcriber.transcribe_file(
        str(tmp_path / "entrevista.m4a.mp4"),
        output_dir=str(tmp_path),
        model_size="turbo",
        language="es",
    )

    mock_extract.assert_called_once()
    assert os.path.exists(result["srt_path"])
    assert os.path.exists(result["txt_path"])
    assert result["srt_path"].endswith("entrevista.srt")
    assert result["txt_path"].endswith("entrevista_transcripcion.md")

    srt_content = open(result["srt_path"], encoding="utf-8").read()
    assert "00:00:00,000 --> 00:00:04,200" in srt_content
    assert "Me gusta mucho el campus" in srt_content

    md_content = open(result["txt_path"], encoding="utf-8").read()
    assert "Puntos clave destacados" in md_content
    assert "[00:00 - 00:04]" in md_content
