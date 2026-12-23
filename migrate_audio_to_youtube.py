import os
import re
import json
import time
import urllib.request
import urllib.parse
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'askharekrishna_backend.settings')
django.setup()

from django.db.models import Q
from kirtan.models import Kirtan


def search_youtube(query):
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html)
    if not m:
        vids = re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
        return [(vid, "") for vid in dict.fromkeys(vids)][:5]

    data = json.loads(m.group(1))
    results = []
    try:
        sections = (
            data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]
            ["sectionListRenderer"]["contents"]
        )
        for sec in sections:
            items = sec.get("itemSectionRenderer", {}).get("contents", [])
            for item in items:
                vr = item.get("videoRenderer")
                if not vr:
                    continue
                vid = vr.get("videoId")
                title_runs = vr.get("title", {}).get("runs", [])
                title = "".join(r.get("text", "") for r in title_runs)
                if vid:
                    results.append((vid, title))
                if len(results) >= 6:
                    break
            if len(results) >= 6:
                break
    except Exception:
        pass
    return results


def run():
    existing_urls = set(
        Kirtan.objects.exclude(Q(videoPath__isnull=True) | Q(videoPath=""))
        .values_list("videoPath", flat=True)
    )
    existing_vids = set()
    for u in existing_urls:
        m = re.search(r"(?:v=|youtu\.be/)([a-zA-Z0-9_-]{11})", u)
        if m:
            existing_vids.add(m.group(1))

    audio_only = (
        Kirtan.objects.exclude(Q(audioPath="") | Q(audioPath__isnull=True))
        .filter(Q(videoPath="") | Q(videoPath__isnull=True))
        .select_related("category")
        .prefetch_related("translations")
        .order_by("category_id", "order", "id")
    )

    total = audio_only.count()
    print(f"Found {total} audio-only kirtans to process.\n")

    matched = 0
    failed = 0

    for idx, k in enumerate(audio_only, 1):
        trans = k.translations.filter(language_code="en").first() or k.translations.first()
        title = trans.title.strip() if trans and trans.title else f"Kirtan {k.id}"
        author = trans.authorName.strip() if trans and trans.authorName else ""
        cat_name = k.category.name if k.category else ""

        # Build clean search query
        if "bhagavad gita" in cat_name.lower():
            query = f"{title} Bhagavad Gita chanting"
        else:
            author_part = author if (author and author.lower() != "traditional") else ""
            query = f"{title} {author_part} ISKCON kirtan bhajan".strip()

        try:
            candidates = search_youtube(query)
        except Exception as e:
            print(f"[{idx}/{total}] [ERR] id={k.id} ({title}): {e}")
            failed += 1
            continue

        chosen = None
        for vid, yt_title in candidates:
            if vid not in existing_vids:
                chosen = (vid, yt_title)
                break
        if not chosen and candidates:
            chosen = candidates[0]

        if not chosen:
            print(f"[{idx}/{total}] [NONE] id={k.id} ({title}) -> no video found")
            failed += 1
            continue

        vid, yt_title = chosen
        yt_url = f"https://www.youtube.com/watch?v={vid}"
        existing_vids.add(vid)

        k.videoPath = yt_url
        k.save(update_fields=["videoPath"])
        matched += 1
        print(f"[{idx}/{total}] [OK] id={k.id} | {cat_name} | {title[:40]} -> {yt_url} (YT: {yt_title[:45]})")
        time.sleep(0.25)

    print(f"\nStep 1 Complete! Matched: {matched}/{total}, Failed: {failed}")


if __name__ == "__main__":
    run()
