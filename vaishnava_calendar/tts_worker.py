"""
Detached background worker to generate `.m4a`-only TTS audio for a
`CalendarObservanceTranslation` without hitting Gunicorn HTTP worker timeouts.

Invoked automatically by Vaishnava Calendar Django Admin ("Generate Audio (.m4a)")
or manually from CLI:
  ./venv/bin/python vaishnava_calendar/tts_worker.py --translation-id <pk>
"""

import argparse
import os
from pathlib import Path
import sys
import time

BACKEND_DIR = Path('/var/www/askharekrishna-platform/backend')


def job_key_for_observance_translation(pk: int) -> str:
    return f"calendar_observance_translation_{pk}"


def run_observance_tts(translation_id: int) -> None:
    from django.conf import settings
    from django.core.cache import cache
    from django.utils import timezone
    from tts_shared import synthesize_article_to_m4a, write_job_status
    from vaishnava_calendar.models import CalendarObservanceTranslation

    job_key = job_key_for_observance_translation(translation_id)
    try:
        trans = CalendarObservanceTranslation.objects.select_related('observance', 'observance__day').get(pk=translation_id)
    except CalendarObservanceTranslation.DoesNotExist:
        write_job_status(job_key, {'status': 'failed', 'error': f'CalendarObservanceTranslation {translation_id} not found.'})
        return

    lang = (trans.language_code or 'en').lower()
    body_text = (trans.description or '').strip()
    title_text = (trans.title or '').strip()
    if not body_text and not title_text:
        write_job_status(job_key, {'status': 'failed', 'error': 'Both title and description are empty.'})
        return

    # If description is blank on a brief observance entry, speak the title cleanly
    effective_subtopic = title_text if body_text else ''
    effective_markdown = body_text if body_text else title_text

    rel_media_path = f"vaishnava_calendar/audios/observance_{trans.observance_id}_{lang}.m4a"
    media_root = Path(getattr(settings, 'MEDIA_ROOT', BACKEND_DIR / 'media'))
    output_m4a_path = media_root / rel_media_path

    write_job_status(job_key, {
        'status': 'running',
        'worker_pid': os.getpid(),
        'chunk': 0,
        'total_chunks': 0,
        'observance_id': trans.observance_id,
        'language': lang,
    })

    def on_progress(chunk_idx: int, total_chunks: int) -> None:
        write_job_status(job_key, {
            'status': 'running',
            'worker_pid': os.getpid(),
            'chunk': chunk_idx,
            'total_chunks': total_chunks,
            'observance_id': trans.observance_id,
            'language': lang,
        })

    try:
        info = synthesize_article_to_m4a(
            subtopic=effective_subtopic,
            article_markdown=effective_markdown,
            lang=lang,
            output_m4a_path=output_m4a_path,
            on_progress=on_progress,
        )
        trans.refresh_from_db()
        trans.audio_file = rel_media_path
        trans.save(update_fields=['audio_file', 'updated_at'])
        if trans.observance_id:
            obs = trans.observance
            obs.updated_at = timezone.now()
            obs.save(update_fields=['updated_at'])
        cache.clear()

        write_job_status(job_key, {
            'status': 'completed',
            'audio_url': f"/media/{rel_media_path}?t={int(time.time())}",
            'audio_path': rel_media_path,
            'duration_sec': info['duration_sec'],
            'size_mb': round(info['size_bytes'] / (1024 * 1024), 2),
            'voice': info['voice'],
            'observance_id': trans.observance_id,
            'language': lang,
        })
    except Exception as exc:
        write_job_status(job_key, {
            'status': 'failed',
            'error': str(exc),
            'observance_id': trans.observance_id,
            'language': lang,
        })
        raise


def main():
    sys.path.insert(0, str(BACKEND_DIR))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'askharekrishna_backend.settings')
    import django
    django.setup()

    parser = argparse.ArgumentParser(description="Background worker for CalendarObservanceTranslation .m4a TTS generation.")
    parser.add_argument('--translation-id', type=int, required=True, help='CalendarObservanceTranslation primary key')
    args = parser.parse_args()
    run_observance_tts(args.translation_id)


if __name__ == '__main__':
    main()
