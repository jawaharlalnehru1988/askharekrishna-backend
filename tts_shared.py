"""
Shared M4A-only Gemini Text-to-Speech (TTS) audio generator for AskHareKrishna.

Key guarantees:
- NEVER writes any `.wav` file to disk. Raw 24 kHz 16-bit PCM (`audio/l16`) bytes
  from Gemini TTS are piped directly from memory into `ffmpeg` to produce a
  compact, fast-streaming `.m4a` (`AAC 64 kbps`, `+faststart`) file.
- Prepends and appends the localized Srila Prabhupada Pranama Mantra and
  Hare Krishna Maha-mantra (automatically avoiding duplication if the text
  already contains the Pranama Mantra).
- Strips Markdown symbols (`#`, `**`, `*`, `>`, `---`, ASCII box drawings, and
  converts Markdown tables into natural spoken sentences) so text is read
  verbatim ("as it is") across Tamil, Kannada, Hindi, Telugu, Malayalam,
  Bengali, and English.
"""

import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Callable

from google import genai

BACKEND_DIR = Path('/var/www/askharekrishna-platform/backend')
STATUS_DIR = Path('/tmp/askharekrishna_tts_status')

DEFAULT_VOICES_BY_LANG = {
    'ta': 'ta-in-advisor-4',
    'kn': 'kn-in-advisor-1',
    'hi': 'hi-in-advisor-10',
    'te': 'te-in-advisor-7',
    'ml': 'ml-in-podcaster-1',
    'bn': 'bn-in-podcaster-1',
    'en': 'Sadaltager',
}

MANTRA_BLOCKS = {
    'en': (
        "nama oṁ viṣṇu-pādāya kṛṣṇa-preṣṭhāya bhū-tale,\n"
        "śrīmate bhaktivedānta-svāmin iti nāmine.\n"
        "namas te sārasvate deve gaura-vāṇī-pracāriṇe,\n"
        "nirviśeṣa-śūnyavādi-pāścātya-deśa-tāriṇe.\n"
        "<short pause>\n"
        "Hare Kṛṣṇa, Hare Kṛṣṇa, Kṛṣṇa Kṛṣṇa, Hare Hare,\n"
        "Hare Rāma, Hare Rāma, Rāma Rāma, Hare Hare."
    ),
    'ta': (
        "நம ஓம் விஷ்ணு-பாதாய கிருஷ்ண-ப்ரேஷ்டாய பூ-தலே,\n"
        "ஸ்ரீமதே பக்திவேதாந்த-ஸ்வாமின் இதி நாமினே.\n"
        "நமஸ் தே ஸாரஸ்வதே தேவே கௌர-வாணீ-ப்ரசாரிணே,\n"
        "நிர்விஷேஷ-ஷூன்யவாதி-பாஷ்சாத்ய-தேஷ-தாரிணே.\n"
        "<short pause>\n"
        "ஹரே கிருஷ்ண ஹரே கிருஷ்ண கிருஷ்ண கிருஷ்ண ஹரே ஹரே,\n"
        "ஹரே ராம ஹரே ராம ராம ராம ஹரே ஹரே."
    ),
    'kn': (
        "ನಮ ಓಂ ವಿಷ್ಣು-ಪಾದಾಯ ಕೃಷ್ಣ-ಪ್ರೇಷ್ಠಾಯ ಭೂತಲೇ,\n"
        "ಶ್ರೀಮತೇ ಭಕ್ತಿವೇದಾಂತ-ಸ್ವಾಮಿನ್ ಇತಿ ನಾಮಿನೇ.\n"
        "ನಮಸ್ತೇ ಸಾರಸ್ವತೇ ದೇವೇ ಗೌರ-ವಾಣೀ-ಪ್ರಚಾರಿಣೇ,\n"
        "ನಿರ್ವಿಶೇಷ-ಶೂನ್ಯವಾದಿ-ಪಾಶ್ಚಾತ್ಯ-ದೇಶ-ತಾರಿಣೇ.\n"
        "<short pause>\n"
        "ಹರೇ ಕೃಷ್ಣ ಹರೇ ಕೃಷ್ಣ ಕೃಷ್ಣ ಕೃಷ್ಣ ಹರೇ ಹರೇ,\n"
        "ಹರೇ ರಾಮ ಹರೇ ರಾಮ ರಾಮ ರಾಮ ಹರೇ ಹರೇ."
    ),
    'hi': (
        "नम ॐ विष्णु-पादाय कृष्ण-प्रेष्ठाय भूतले,\n"
        "श्रीमते भक्तिवेदान्त-स्वामिन् इति नामिने।\n"
        "नमस्ते सारस्वते देवे गौर-वाणी-प्रचारिणे,\n"
        "निर्विशेष-शून्यवादि-पाश्चात्य-देश-तारिणे॥\n"
        "<short pause>\n"
        "हरे कृष्ण हरे कृष्ण कृष्ण कृष्ण हरे हरे,\n"
        "हरे राम हरे राम राम राम हरे हरे॥"
    ),
    'te': (
        "నమ ఓం విష్ణు-పాదాయ కృష్ణ-ప్రేష్ఠాయ భూతలే,\n"
        "శ్రీమతే భక్తివేదాంత-స్వామిన్ ఇతి నామినే.\n"
        "నమస్తే సారస్వతే దేవే గౌర-వాణీ-ప్రచారిణే,\n"
        "నిర్విశేష-శూన్యవాది-పాశ్చాత్య-దేశ-తారిణే.\n"
        "<short pause>\n"
        "హరే కృష్ణ హరే కృష్ణ కృష్ణ కృష్ణ హరే హరే,\n"
        "హరే రామ హరే రామ రామ రామ హరే హరే."
    ),
    'ml': (
        "നമ ഓം വിഷ്ണു-പാദായ കൃഷ്ണ-പ്രേഷ്ഠായ ഭൂതലേ,\n"
        "ശ്രീമതേ ഭക്തിവേദാന്ത-സ്വാമിൻ ഇതി നാമിനേ.\n"
        "നമസ്തേ സാരസ്വതേ ദേവേ ഗൗര-വാണീ-പ്രചാരിണേ,\n"
        "നിർവിശേഷ-ശൂന്യവാദി-പാശ്ചാത്യ-ദേശ-താരിണേ.\n"
        "<short pause>\n"
        "ഹരേ കൃഷ്ണ ഹരേ കൃഷ്ണ കൃഷ്ണ കൃഷ്ണ ഹരേ ഹരേ,\n"
        "ഹരേ രാമ ഹരേ രാമ രാമ രാമ ഹരേ ഹരേ."
    ),
    'bn': (
        "নম ওঁ বিষ্ণুপাদায় কৃষ্ণপ্রেষ্ঠায় ভূতলে,\n"
        "শ্রীমতে ভক্তিবেদান্তস্বামিন্ ইতি নামিনে।\n"
        "নমস্তে সারস্বতে দেবে গৌরবাণীপ্রচারিণে,\n"
        "নির্বিশেষশূন্যবাদীপাশ্চাত্যদেশতারিণে॥\n"
        "<short pause>\n"
        "হরে কৃষ্ণ হরে কৃষ্ণ কৃষ্ণ কৃষ্ণ হরে হরে,\n"
        "হরে রাম হরে রাম রাম রাম হরে হরে॥"
    ),
}

PRANAMA_DETECT_RE = re.compile(
    r'(viṣṇu-pādāya|visnu-padaya|விஷ்ணு-பாதாய|विष्णु-पादाय|ವಿಷ್ಣು-ಪಾದಾಯ|విష్ణు-పాదాయ|വിഷ്ണു-പാദായ|বিষ্ণুপাদায়)',
    re.I,
)


def load_gemini_api_key(explicit_key: str | None = None) -> str | None:
    if explicit_key:
        return explicit_key.strip()
    for var in ('GEMINI_API_KEY', 'GOOGLE_API_KEY'):
        if os.environ.get(var):
            return os.environ[var].strip()
    env_file = BACKEND_DIR / '.env.production'
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            if k.strip() in ('GEMINI_API_KEY', 'GOOGLE_API_KEY') and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def convert_markdown_tables_to_speech(md_text: str) -> str:
    lines = md_text.splitlines()
    out_lines = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if (
            line.startswith('|')
            and line.endswith('|')
            and i + 1 < len(lines)
            and re.match(r'^\|\s*[-:]+', lines[i + 1].strip())
        ):
            headers = [c.strip() for c in line.strip('|').split('|')]
            i += 2
            while i < len(lines) and lines[i].strip().startswith('|'):
                cells = [c.strip() for c in lines[i].strip().strip('|').split('|')]
                parts = [f"{h}: {c}" for h, c in zip(headers, cells) if c]
                if parts:
                    out_lines.append('. '.join(parts) + '.\n')
                i += 1
            continue
        out_lines.append(lines[i])
        i += 1
    return '\n'.join(out_lines)


def markdown_to_verbatim_transcript(subtopic: str, md_article: str, lang: str) -> str:
    lang = (lang or 'en').lower()
    mantra = MANTRA_BLOCKS.get(lang, MANTRA_BLOCKS['en'])

    # Remove fenced ASCII diagram / code blocks' box-drawing characters while preserving readable words
    text = re.sub(r'```[^\n]*\n(.*?)```', lambda m: re.sub(r'[┌┐└┘├┤┬┴┼─│═║╔╗╚╝╠╣╦╩╬]+', ' ', m.group(1)), md_article, flags=re.S)
    text = convert_markdown_tables_to_speech(text)

    # Remove duplicate top H1 title if it repeats subtopic
    lines = text.lstrip().splitlines()
    if lines and re.match(r'^#\s+', lines[0]):
        first_heading = re.sub(r'^#\s+|\*+', '', lines[0]).strip()
        if first_heading.lower() == (subtopic or '').strip().lower():
            text = '\n'.join(lines[1:])

    text = re.sub(r'^\s*---+\s*$', '<short pause>', text, flags=re.M)
    text = re.sub(r'^#{1,6}\s*(.+?)\s*$', r'\1. <short pause>', text, flags=re.M)
    text = re.sub(r'^\s*>\s?', '', text, flags=re.M)
    text = re.sub(r'^\s*[\*\-\+]\s+', '', text, flags=re.M)
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text, flags=re.S)
    text = re.sub(r'\*(.+?)\*', r'\1', text, flags=re.S)
    text = re.sub(r'\*+', '', text)
    # Strip Grantha phonetic superscript digits (¹ ² ³ ⁴) so TTS does not read numbers mid-word
    text = re.sub(r'[\u00b9\u00b2\u00b3\u2070-\u2079]', '', text)
    text = re.sub(r'`(.+?)`', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', text)
    text = re.sub(r'\n{3,}', '\n\n', text).strip()

    already_has_opening_pranama = bool(PRANAMA_DETECT_RE.search(text[:900]))
    opening = "" if already_has_opening_pranama else f"{mantra}\n<long pause>\n\n"
    title_block = f"{subtopic.strip()}.\n<long pause>\n\n" if subtopic and subtopic.strip() else ""
    closing = f"\n\n<long pause>\n{mantra}"

    return f"{opening}{title_block}{text}{closing}"


def split_into_chunks(transcript: str, max_chars: int = 2800) -> list[str]:
    paragraphs = [p.strip() for p in transcript.split('\n\n') if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for p in paragraphs:
        if len(p) > max_chars:
            # Split very long single paragraphs on sentence boundaries
            sentences = re.split(r'(?<=[\.\!\?।॥])\s+', p)
            for s in sentences:
                if not s.strip():
                    continue
                if current and current_len + len(s) + 2 > max_chars:
                    chunks.append('\n\n'.join(current))
                    current = [s]
                    current_len = len(s)
                else:
                    current.append(s)
                    current_len += len(s) + 2
            continue
        if current and current_len + len(p) + 2 > max_chars:
            chunks.append('\n\n'.join(current))
            current = [p]
            current_len = len(p)
        else:
            current.append(p)
            current_len += len(p) + 2
    if current:
        chunks.append('\n\n'.join(current))
    return chunks


def encode_pcm_to_m4a(pcm_bytes: bytes, output_m4a_path: Path, sample_rate: int = 24000) -> None:
    """Pipes raw 16-bit signed little-endian mono PCM directly into ffmpeg -> .m4a (NO .wav on disk!)."""
    output_m4a_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_m4a_path.with_suffix('.tmp.m4a')
    ffmpeg_bin = shutil.which('ffmpeg') or ('/usr/bin/ffmpeg' if Path('/usr/bin/ffmpeg').exists() else 'ffmpeg')
    proc = subprocess.run(
        [
            ffmpeg_bin, '-y', '-loglevel', 'error',
            '-f', 's16le',
            '-ar', str(sample_rate),
            '-ac', '1',
            '-i', 'pipe:0',
            '-c:a', 'aac',
            '-b:a', '64k',
            '-movflags', '+faststart',
            str(tmp_path),
        ],
        input=pcm_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        tmp_path.unlink(missing_ok=True)
        err = proc.stderr.decode('utf-8', errors='replace')
        raise RuntimeError(f"ffmpeg M4A encoding failed: {err}")
    tmp_path.replace(output_m4a_path)


def synthesize_article_to_m4a(
    *,
    subtopic: str,
    article_markdown: str,
    lang: str,
    output_m4a_path: Path,
    model: str | None = None,
    voice: str | None = None,
    style: str = '',
    api_key: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Synthesizes full verbatim audio directly to an `.m4a` file without writing `.wav`."""
    resolved_key = load_gemini_api_key(api_key)
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is not configured in .env.production or environment.")

    resolved_model = model or os.environ.get('GEMINI_TTS_MODEL', 'gemini-3.8-flash-tts')
    lang_code = (lang or 'en').lower()
    voice_id = voice or DEFAULT_VOICES_BY_LANG.get(lang_code, 'Sadaltager')

    transcript = markdown_to_verbatim_transcript(subtopic, article_markdown, lang_code)
    chunks = split_into_chunks(transcript)
    if not chunks:
        raise ValueError("Transcript is empty; nothing to synthesize.")

    client = genai.Client(
        api_key=resolved_key,
        http_options={'api_version': 'v1beta', 'timeout': 120_000},
    )

    sample_rate = 24000
    pcm_frames = bytearray()
    inter_chunk_silence = b'\x00' * int(sample_rate * 2 * 0.4)

    for idx, chunk_text in enumerate(chunks, 1):
        if on_progress:
            on_progress(idx, len(chunks))
        content_item: dict = {
            'type': 'text',
            'text': chunk_text,
        }
        if style:
            content_item['annotations'] = [{
                'type': 'speech_metadata',
                'style': style,
            }]

        interaction = None
        last_err = None
        for attempt in range(1, 4):
            try:
                interaction = client.interactions.create(
                    model=resolved_model,
                    input=[{
                        'type': 'user_input',
                        'content': [content_item],
                    }],
                    response_format={
                        'type': 'audio',
                        'mime_type': 'audio/l16',
                        'sample_rate': sample_rate,
                    },
                    generation_config={
                        'speech_config': [{'voice': voice_id}],
                    },
                    store=False,
                )
                if interaction.output_audio and interaction.output_audio.data:
                    break
                last_err = RuntimeError(f"Empty audio returned on chunk {idx}/{len(chunks)}")
            except Exception as exc:
                last_err = exc
                if attempt < 3:
                    time.sleep(2 * attempt)
                else:
                    raise
        if not interaction or not interaction.output_audio or not interaction.output_audio.data:
            raise last_err or RuntimeError(f"Gemini TTS returned empty audio on chunk {idx}/{len(chunks)}.")
        raw_pcm = base64.b64decode(interaction.output_audio.data)
        if pcm_frames:
            pcm_frames.extend(inter_chunk_silence)
        pcm_frames.extend(raw_pcm)

    encode_pcm_to_m4a(bytes(pcm_frames), output_m4a_path, sample_rate=sample_rate)
    duration_sec = len(pcm_frames) / (sample_rate * 2)
    return {
        'path': str(output_m4a_path),
        'size_bytes': output_m4a_path.stat().st_size,
        'duration_sec': round(duration_sec, 1),
        'chunks': len(chunks),
        'voice': voice_id,
        'model': resolved_model,
    }


# ------------------------------------------------------------------------------
# Lightweight background job status helpers (immune to Gunicorn worker timeouts)
# ------------------------------------------------------------------------------

def status_file_for(job_key: str) -> Path:
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    return STATUS_DIR / f"{job_key}.json"


def write_job_status(job_key: str, data: dict) -> None:
    path = status_file_for(job_key)
    payload = {**data, 'updated_at': time.time()}
    tmp = path.with_suffix('.tmp.json')
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(path)


def read_job_status(job_key: str) -> dict | None:
    path = status_file_for(job_key)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        if data.get('status') == 'running':
            age = time.time() - data.get('updated_at', 0)
            worker_pid = data.get('worker_pid')
            # Immediately detect if the background worker process exited or was killed (e.g. service restart)
            if worker_pid and not Path(f"/proc/{int(worker_pid)}").exists():
                dead_state = {
                    'status': 'failed',
                    'error': 'Background worker was interrupted (for example, during a server restart). Please click Generate Audio (.m4a) again.',
                }
                write_job_status(job_key, dead_state)
                return dead_state
            if not worker_pid and age > 20:
                dead_state = {
                    'status': 'failed',
                    'error': 'Background worker did not start cleanly. Please click Generate Audio (.m4a) again.',
                }
                write_job_status(job_key, dead_state)
                return dead_state
            if age > 900:
                timeout_state = {'status': 'failed', 'error': 'Timed out after 15 minutes.'}
                write_job_status(job_key, timeout_state)
                return timeout_state
        return data
    except Exception:
        return None
