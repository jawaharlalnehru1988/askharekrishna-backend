"""
Detached background worker to generate `.m4a`-only TTS audio for a
`DebateArticleTranslation` without hitting Gunicorn HTTP worker timeouts.

Also syncs `audioPath` automatically to the mirrored Cooking "Why Veg?"
translation when the Debate article belongs to Category 27 ("Why Veg?", IDs 297..371).
"""

import argparse
import os
from pathlib import Path
import sys
import time

BACKEND_DIR = Path('/var/www/askharekrishna-platform/backend')


def job_key_for_debate_translation(pk: int) -> str:
    return f"debate_translation_{pk}"


def run_debate_tts(translation_id: int) -> None:
    from django.conf import settings
    from django.core.cache import cache
    from cooking.models import CookingArticle, CookingArticleTranslation
    from debate.models import DebateArticleTranslation
    from tts_shared import synthesize_article_to_m4a, write_job_status

    job_key = job_key_for_debate_translation(translation_id)
    try:
        trans = DebateArticleTranslation.objects.select_related('article_parent').get(pk=translation_id)
    except DebateArticleTranslation.DoesNotExist:
        write_job_status(job_key, {'status': 'failed', 'error': f'DebateArticleTranslation {translation_id} not found.'})
        return

    lang = (trans.language or 'en').lower()
    body_text = (trans.article or '').strip()
    title_text = (trans.subTopic or '').strip()
    if not body_text:
        write_job_status(job_key, {'status': 'failed', 'error': 'Debate article text is empty.'})
        return

    rel_media_path = f"debate/audio/debate_{trans.article_parent_id}_{lang}.m4a"
    media_root = Path(getattr(settings, 'MEDIA_ROOT', BACKEND_DIR / 'media'))
    output_m4a_path = media_root / rel_media_path

    write_job_status(job_key, {
        'status': 'running',
        'worker_pid': os.getpid(),
        'chunk': 0,
        'total_chunks': 0,
        'article_id': trans.article_parent_id,
        'language': lang,
    })

    def on_progress(chunk_idx: int, total_chunks: int) -> None:
        write_job_status(job_key, {
            'status': 'running',
            'worker_pid': os.getpid(),
            'chunk': chunk_idx,
            'total_chunks': total_chunks,
            'article_id': trans.article_parent_id,
            'language': lang,
        })

    try:
        info = synthesize_article_to_m4a(
            subtopic=title_text,
            article_markdown=body_text,
            lang=lang,
            output_m4a_path=output_m4a_path,
            on_progress=on_progress,
        )
        trans.refresh_from_db()
        trans.audioPath = rel_media_path
        trans.save(update_fields=['audioPath', 'updated_at'])
        if trans.article_parent_id:
            trans.article_parent.save(update_fields=['updated_at'])

        # Auto-sync mirrored Cooking "Why Veg?" article if applicable (Debate 297..371 -> Cooking +229)
        if trans.debateCategory_id == 27 and 297 <= trans.article_parent_id <= 371:
            cid = trans.article_parent_id + 229
            c_tr = CookingArticleTranslation.objects.filter(article_parent_id=cid, language_code=lang).first()
            if c_tr:
                c_tr.audioPath = rel_media_path
                c_tr.save(update_fields=['audioPath', 'updated_at'])
                CookingArticle.objects.filter(id=cid).update(updated_at=trans.updated_at)

        cache.clear()

        write_job_status(job_key, {
            'status': 'completed',
            'audio_url': f"/media/{rel_media_path}?t={int(time.time())}",
            'audio_path': rel_media_path,
            'duration_sec': info['duration_sec'],
            'size_mb': round(info['size_bytes'] / (1024 * 1024), 2),
            'voice': info['voice'],
            'article_id': trans.article_parent_id,
            'language': lang,
        })
    except Exception as exc:
        write_job_status(job_key, {
            'status': 'failed',
            'error': str(exc),
            'article_id': trans.article_parent_id,
            'language': lang,
        })
        raise


def main():
    sys.path.insert(0, str(BACKEND_DIR))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'askharekrishna_backend.settings')
    import django
    django.setup()

    parser = argparse.ArgumentParser(description="Background worker for DebateArticleTranslation .m4a TTS generation.")
    parser.add_argument('--translation-id', type=int, required=True, help='DebateArticleTranslation primary key')
    args = parser.parse_args()
    run_debate_tts(args.translation_id)


if __name__ == '__main__':
    main()
