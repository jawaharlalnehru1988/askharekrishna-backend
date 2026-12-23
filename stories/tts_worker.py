"""
Detached background worker to generate `.m4a` TTS audio for a `StoryTranslation`
without hitting Gunicorn HTTP worker timeouts.

Invoked automatically by Stories Django Admin ("Generate Audio (.m4a)" button)
or manually from CLI:
  ./venv/bin/python stories/tts_worker.py --translation-id <pk>
"""

import argparse
import os
from pathlib import Path
import sys
import time

BACKEND_DIR = Path('/var/www/askharekrishna-platform/backend')


def job_key_for_story_translation(pk: int) -> str:
    return f"story_translation_{pk}"


def run_story_tts(translation_id: int) -> None:
    from django.conf import settings
    from django.core.cache import cache
    from stories.models import StoryTranslation
    from tts_shared import synthesize_article_to_m4a, write_job_status

    job_key = job_key_for_story_translation(translation_id)
    try:
        trans = StoryTranslation.objects.select_related('story').get(pk=translation_id)
    except StoryTranslation.DoesNotExist:
        write_job_status(job_key, {'status': 'failed', 'error': f'StoryTranslation {translation_id} not found.'})
        return

    lang = (trans.language_code or 'en').lower()
    rel_media_path = f"stories/audio/story_{trans.story_id}_{lang}.m4a"
    media_root = Path(getattr(settings, 'MEDIA_ROOT', BACKEND_DIR / 'media'))
    output_m4a_path = media_root / rel_media_path

    write_job_status(job_key, {
        'status': 'running',
        'worker_pid': os.getpid(),
        'chunk': 0,
        'total_chunks': 0,
        'story_id': trans.story_id,
        'language': lang,
    })

    def on_progress(chunk_idx: int, total_chunks: int) -> None:
        write_job_status(job_key, {
            'status': 'running',
            'worker_pid': os.getpid(),
            'chunk': chunk_idx,
            'total_chunks': total_chunks,
            'story_id': trans.story_id,
            'language': lang,
        })

    try:
        info = synthesize_article_to_m4a(
            subtopic=trans.subTopic,
            article_markdown=trans.article,
            lang=lang,
            output_m4a_path=output_m4a_path,
            on_progress=on_progress,
        )
        # Attach .m4a file (with cache-busting timestamp not needed in DB path; file replaced atomically)
        trans.refresh_from_db()
        trans.audioPath = rel_media_path
        trans.save(update_fields=['audioPath', 'updated_at'])
        if trans.story_id:
            trans.story.save(update_fields=['updated_at'])
        cache.clear()

        write_job_status(job_key, {
            'status': 'completed',
            'audio_url': f"/media/{rel_media_path}?t={int(time.time())}",
            'audio_path': rel_media_path,
            'duration_sec': info['duration_sec'],
            'size_mb': round(info['size_bytes'] / (1024 * 1024), 2),
            'voice': info['voice'],
            'story_id': trans.story_id,
            'language': lang,
        })
    except Exception as exc:
        write_job_status(job_key, {
            'status': 'failed',
            'error': str(exc),
            'story_id': trans.story_id,
            'language': lang,
        })
        raise


def main():
    sys.path.insert(0, str(BACKEND_DIR))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'askharekrishna_backend.settings')
    import django
    django.setup()

    parser = argparse.ArgumentParser(description="Background worker for StoryTranslation .m4a TTS generation.")
    parser.add_argument('--translation-id', type=int, required=True, help='StoryTranslation primary key')
    args = parser.parse_args()
    run_story_tts(args.translation_id)


if __name__ == '__main__':
    main()
