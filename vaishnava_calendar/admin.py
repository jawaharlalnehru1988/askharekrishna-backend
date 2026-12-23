import datetime
from pathlib import Path
import subprocess
import sys

from django.contrib import admin, messages
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from tts_shared import read_job_status, write_job_status
from .models import CalendarDay, CalendarObservance, CalendarObservanceTranslation
from .tts_worker import job_key_for_observance_translation


def _render_calendar_tts_poller_script(status_url: str, container_id: str) -> str:
    return (
        f'<script>(function(){{'
        f'var el=document.getElementById("{container_id}");if(!el)return;'
        f'var timer=setInterval(function(){{'
        f'fetch("{status_url}",{{credentials:"same-origin"}}).then(function(r){{return r.json();}}).then(function(d){{'
        f'if(d.status==="running"){{'
        f'var lbl=d.total_chunks>0?("Chunk "+d.chunk+"/"+d.total_chunks):"Starting...";'
        f'var sp=el.querySelector(".tts-progress-text");if(sp)sp.textContent="⏳ Generating .m4a ("+lbl+")...";'
        f'}}else if(d.status==="completed"||d.status==="failed"){{'
        f'clearInterval(timer);window.location.reload();'
        f'}}'
        f'}}).catch(function(){{}});'
        f'}},4000);'
        f'}})();</script>'
    )


def render_observance_translation_audio_bar(obj) -> str:
    if not obj or not getattr(obj, 'pk', None):
        return mark_safe('<em style="color:#888;">Save this translation first to generate .m4a audio.</em>')

    lang_upper = (obj.language_code or 'en').upper()
    gen_url = reverse('admin:vaishnava_calendar_calendarobservancetranslation_generate_audio', args=[obj.pk])
    status_url = reverse('admin:vaishnava_calendar_calendarobservancetranslation_audio_status', args=[obj.pk])
    job = read_job_status(job_key_for_observance_translation(obj.pk))
    container_id = f"cal-obs-tts-bar-{obj.pk}"

    if job and job.get('status') == 'running':
        chunk_info = (
            f"Chunk {job.get('chunk', 0)}/{job.get('total_chunks', 0)}"
            if job.get('total_chunks')
            else "Starting..."
        )
        html = format_html(
            '<div id="{}" style="display:flex;align-items:center;gap:12px;padding:10px 14px;background:#fffbeb;border:1px solid #f59e0b;border-radius:6px;margin-top:6px;">'
            '<strong class="tts-progress-text" style="color:#b45309;font-size:13px;">⏳ Generating .m4a ({})...</strong>'
            '<span style="color:#78350f;font-size:12px;">Auto-updates when ready — only lightweight .m4a is stored.</span>'
            '</div>',
            container_id,
            chunk_info,
        )
        return mark_safe(str(html) + _render_calendar_tts_poller_script(status_url, container_id))

    err_banner = ''
    if job and job.get('status') == 'failed' and job.get('error'):
        err_banner = str(format_html(
            '<div style="color:#dc2626;font-size:12px;margin-bottom:6px;font-weight:600;">⚠️ Last attempt failed: {}</div>',
            job.get('error'),
        ))

    has_audio = bool(obj.audio_file and str(obj.audio_file).strip())
    if has_audio:
        audio_url = obj.audio_file.url
        return format_html(
            '<div id="{}" style="padding:10px 14px;background:#f0fdf4;border:1px solid #86efac;border-radius:6px;margin-top:6px;">'
            '{}'
            '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px;">'
            '<strong style="color:#15803d;font-size:13px;">✅ Audio Ready (.m4a) [{}]</strong>'
            '<audio controls preload="none" src="{}" style="height:32px;max-width:280px;"></audio>'
            '<a href="{}" class="button" style="background:#059669;color:#fff;padding:6px 14px;border-radius:4px;text-decoration:none;font-weight:600;font-size:12px;" '
            'onclick="return confirm(\'Regenerate .m4a audio via Gemini TTS for [{}]?\');">'
            '🔄 Regenerate Audio (.m4a)'
            '</a>'
            '</div></div>',
            container_id,
            mark_safe(err_banner),
            lang_upper,
            audio_url,
            gen_url,
            lang_upper,
        )

    return format_html(
        '<div id="{}" style="padding:10px 14px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:6px;margin-top:6px;">'
        '{}'
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px;">'
        '<strong style="color:#64748b;font-size:13px;">🔇 No Audio Attached [{}]</strong> &nbsp;|&nbsp; '
        '<a href="{}" class="button" style="background:#059669;color:#fff;padding:6px 14px;border-radius:4px;text-decoration:none;font-weight:600;font-size:12px;" '
        'onclick="return confirm(\'Generate .m4a audio via Gemini TTS for [{}]?\');">'
        '🔊 Generate Audio (.m4a)'
        '</a>'
        '</div></div>',
        container_id,
        mark_safe(err_banner),
        lang_upper,
        gen_url,
        lang_upper,
    )


class UpcomingObservancePeriodFilter(admin.SimpleListFilter):
    title = 'Date Period'
    parameter_name = 'period'

    def lookups(self, request, model_admin):
        return (
            ('upcoming', 'Upcoming (From Today)'),
            ('today', 'Today'),
            ('this_week', 'Next 7 Days'),
            ('this_month', 'This Month'),
            ('past', 'Past Events'),
            ('all', 'All Dates (Full Archive)'),
        )

    def choices(self, changelist):
        for lookup, title in self.lookup_choices:
            yield {
                'selected': self.value() == lookup or (self.value() is None and lookup == 'upcoming'),
                'query_string': changelist.get_query_string({self.parameter_name: lookup}, []),
                'display': title,
            }

    def queryset(self, request, queryset):
        today = timezone.localdate()
        val = self.value()

        # If user searches or uses date hierarchy, don't restrict unless explicitly chosen
        if 'q' in request.GET or any(k.startswith('day__event_date') for k in request.GET):
            if val == 'upcoming':
                return queryset.filter(day__event_date__gte=today)
            elif val == 'past':
                return queryset.filter(day__event_date__lt=today)
            return queryset

        if val == 'upcoming' or val is None:
            return queryset.filter(day__event_date__gte=today)
        elif val == 'today':
            return queryset.filter(day__event_date=today)
        elif val == 'this_week':
            return queryset.filter(day__event_date__gte=today, day__event_date__lte=today + datetime.timedelta(days=7))
        elif val == 'this_month':
            return queryset.filter(day__event_date__year=today.year, day__event_date__month=today.month)
        elif val == 'past':
            return queryset.filter(day__event_date__lt=today)
        elif val == 'all':
            return queryset
        return queryset


class UpcomingDayPeriodFilter(admin.SimpleListFilter):
    title = 'Date Period'
    parameter_name = 'period'

    def lookups(self, request, model_admin):
        return (
            ('upcoming', 'Upcoming (From Today)'),
            ('today', 'Today'),
            ('this_week', 'Next 7 Days'),
            ('this_month', 'This Month'),
            ('past', 'Past Days'),
            ('all', 'All Days (Full Archive)'),
        )

    def choices(self, changelist):
        for lookup, title in self.lookup_choices:
            yield {
                'selected': self.value() == lookup or (self.value() is None and lookup == 'upcoming'),
                'query_string': changelist.get_query_string({self.parameter_name: lookup}, []),
                'display': title,
            }

    def queryset(self, request, queryset):
        today = timezone.localdate()
        val = self.value()

        if 'q' in request.GET or any(k.startswith('event_date') for k in request.GET):
            if val == 'upcoming':
                return queryset.filter(event_date__gte=today)
            elif val == 'past':
                return queryset.filter(event_date__lt=today)
            return queryset

        if val == 'upcoming' or val is None:
            return queryset.filter(event_date__gte=today)
        elif val == 'today':
            return queryset.filter(event_date=today)
        elif val == 'this_week':
            return queryset.filter(event_date__gte=today, event_date__lte=today + datetime.timedelta(days=7))
        elif val == 'this_month':
            return queryset.filter(event_date__year=today.year, event_date__month=today.month)
        elif val == 'past':
            return queryset.filter(event_date__lt=today)
        elif val == 'all':
            return queryset
        return queryset


class CalendarObservanceTranslationInline(admin.StackedInline):
    model = CalendarObservanceTranslation
    extra = 1
    fields = ('language_code', 'title', 'description', 'audio_file', 'generate_audio_controls')
    readonly_fields = ('generate_audio_controls',)

    def generate_audio_controls(self, obj):
        return render_observance_translation_audio_bar(obj)

    generate_audio_controls.short_description = 'AI Audio (.m4a)'


class CalendarObservanceInline(admin.TabularInline):
    model = CalendarObservance
    extra = 1
    fields = ('order', 'category', 'image')
    ordering = ('order', 'id')


@admin.register(CalendarDay)
class CalendarDayAdmin(admin.ModelAdmin):
    list_display = (
        'event_date',
        'day_of_week',
        'is_ekadashi_badge',
        'ekadashi_name',
        'is_fast_day_badge',
        'break_fast_window_display',
        'observances_count',
    )
    list_filter = (UpcomingDayPeriodFilter, 'is_ekadashi', 'is_fast_day')
    search_fields = ('event_date', 'ekadashi_name', 'observances__translations__title', 'fast_details')
    date_hierarchy = 'event_date'
    ordering = ('event_date',)
    inlines = [CalendarObservanceInline]

    fieldsets = (
        ('General Date Information', {
            'fields': ('event_date', 'day_of_week')
        }),
        ('Ekadashi & Fasting Details', {
            'fields': (
                'is_ekadashi',
                'ekadashi_name',
                'is_fast_day',
                'fast_details',
            )
        }),
        ('Parana (Break-Fast Window)', {
            'fields': ('break_fast_start', 'break_fast_end')
        }),
    )

    @admin.display(description='Ekadashi', boolean=True)
    def is_ekadashi_badge(self, obj):
        return obj.is_ekadashi

    @admin.display(description='Fast Day', boolean=True)
    def is_fast_day_badge(self, obj):
        return obj.is_fast_day

    @admin.display(description='Break Fast Window')
    def break_fast_window_display(self, obj):
        if obj.break_fast_start and obj.break_fast_end:
            return f"{obj.break_fast_start.strftime('%H:%M')} - {obj.break_fast_end.strftime('%H:%M')}"
        return "-"

    @admin.display(description='Observances')
    def observances_count(self, obj):
        count = obj.observances.count()
        return f"{count} item(s)"


@admin.register(CalendarObservance)
class CalendarObservanceAdmin(admin.ModelAdmin):
    list_display = ('title_display', 'category', 'day', 'languages_list', 'audio_generation_controls', 'order', 'has_image')
    list_filter = (UpcomingObservancePeriodFilter, 'category', 'translations__language_code')
    search_fields = ('translations__title', 'translations__description', 'day__event_date')
    date_hierarchy = 'day__event_date'
    ordering = ('day__event_date', 'order')
    inlines = [CalendarObservanceTranslationInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('day').prefetch_related('translations')

    @admin.display(description='Title (English)')
    def title_display(self, obj):
        return obj.title

    @admin.display(description='Languages')
    def languages_list(self, obj):
        langs = sorted({t.language_code.upper() for t in obj.translations.all()})
        return ', '.join(langs) if langs else '-'

    @admin.display(description='Generate Audio (.m4a)')
    def audio_generation_controls(self, obj):
        translations = sorted(obj.translations.all(), key=lambda x: x.language_code or '')
        if not translations:
            return '-'
        chips = []
        scripts = []
        for t in translations:
            lang_up = (t.language_code or 'en').upper()
            gen_url = reverse('admin:vaishnava_calendar_calendarobservancetranslation_generate_audio', args=[t.pk])
            status_url = reverse('admin:vaishnava_calendar_calendarobservancetranslation_audio_status', args=[t.pk])
            job = read_job_status(job_key_for_observance_translation(t.pk))
            cid = f"cal-obs-list-tts-{t.pk}"

            if job and job.get('status') == 'running':
                c_txt = f"{job.get('chunk', 0)}/{job.get('total_chunks', 0)}" if job.get('total_chunks') else "..."
                chips.append(str(format_html(
                    '<span id="{}" style="display:inline-flex;align-items:center;padding:3px 8px;border-radius:4px;background:#fef3c7;border:1px solid #f59e0b;color:#b45309;font-size:11px;font-weight:700;">'
                    '<span class="tts-progress-text">⏳ {} ({})</span></span>',
                    cid,
                    lang_up,
                    c_txt,
                )))
                scripts.append(_render_calendar_tts_poller_script(status_url, cid))
            elif t.audio_file and str(t.audio_file).strip():
                chips.append(str(format_html(
                    '<span style="display:inline-flex;align-items:center;gap:4px;padding:2px 6px;border-radius:4px;background:#dcfce7;border:1px solid #86efac;font-size:11px;font-weight:700;">'
                    '<a href="{}" target="_blank" title="Play {} .m4a" style="color:#15803d;text-decoration:none;">▶️ {}</a>'
                    '<a href="{}" title="Regenerate {} .m4a" style="color:#047857;text-decoration:none;" onclick="return confirm(\'Regenerate .m4a audio for {} [{}]?\');">🔄</a>'
                    '</span>',
                    t.audio_file.url,
                    lang_up,
                    lang_up,
                    gen_url,
                    lang_up,
                    t.title,
                    lang_up,
                )))
            else:
                chips.append(str(format_html(
                    '<a href="{}" style="display:inline-flex;align-items:center;padding:3px 8px;border-radius:4px;background:#059669;color:#fff;text-decoration:none;font-size:11px;font-weight:700;" '
                    'title="Generate .m4a Audio for {}" onclick="return confirm(\'Generate .m4a audio via Gemini TTS for {} [{}]?\');">'
                    '🔊 {}'
                    '</a>',
                    gen_url,
                    lang_up,
                    t.title,
                    lang_up,
                    lang_up,
                )))
        return mark_safe(
            '<div style="display:flex;flex-wrap:wrap;gap:5px;max-width:290px;">'
            + ''.join(chips)
            + '</div>'
            + ''.join(scripts)
        )

    @admin.display(description='Image', boolean=True)
    def has_image(self, obj):
        return bool(obj.image)


@admin.register(CalendarObservanceTranslation)
class CalendarObservanceTranslationAdmin(admin.ModelAdmin):
    list_display = ('title', 'language_code', 'observance', 'has_audio', 'quick_generate_audio_btn')
    list_filter = ('language_code', 'observance__category')
    search_fields = ('title', 'description', 'observance__day__event_date')
    fields = ('observance', 'language_code', 'title', 'description', 'audio_file', 'generate_audio_controls')
    readonly_fields = ('generate_audio_controls',)

    @admin.display(description='Audio File', boolean=True)
    def has_audio(self, obj):
        return bool(obj.audio_file)

    @admin.display(description='AI Audio (.m4a)')
    def generate_audio_controls(self, obj):
        return render_observance_translation_audio_bar(obj)

    @admin.display(description='Generate Audio (.m4a)')
    def quick_generate_audio_btn(self, obj):
        lang_up = (obj.language_code or 'en').upper()
        gen_url = reverse('admin:vaishnava_calendar_calendarobservancetranslation_generate_audio', args=[obj.pk])
        status_url = reverse('admin:vaishnava_calendar_calendarobservancetranslation_audio_status', args=[obj.pk])
        job = read_job_status(job_key_for_observance_translation(obj.pk))
        cid = f"cal-trans-list-tts-{obj.pk}"

        if job and job.get('status') == 'running':
            c_txt = f"{job.get('chunk', 0)}/{job.get('total_chunks', 0)}" if job.get('total_chunks') else "..."
            html = format_html(
                '<span id="{}" style="display:inline-flex;align-items:center;padding:3px 8px;border-radius:4px;background:#fef3c7;border:1px solid #f59e0b;color:#b45309;font-size:11px;font-weight:700;">'
                '<span class="tts-progress-text">⏳ Generating ({})</span></span>',
                cid,
                c_txt,
            )
            return mark_safe(str(html) + _render_calendar_tts_poller_script(status_url, cid))

        if obj.audio_file and str(obj.audio_file).strip():
            return format_html(
                '<span style="display:inline-flex;align-items:center;gap:6px;">'
                '<a href="{}" target="_blank" style="color:#15803d;font-weight:700;font-size:12px;text-decoration:none;">▶️ Play .m4a</a>'
                '<a href="{}" class="button" style="background:#059669;color:#fff;padding:3px 9px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:700;" '
                'onclick="return confirm(\'Regenerate .m4a audio for {} [{}]?\');">🔄 Regenerate</a>'
                '</span>',
                obj.audio_file.url,
                gen_url,
                obj.title,
                lang_up,
            )

        return format_html(
            '<a href="{}" class="button" style="background:#059669;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:700;" '
            'onclick="return confirm(\'Generate .m4a audio via Gemini TTS for {} [{}]?\');">🔊 Generate Audio (.m4a)</a>',
            gen_url,
            obj.title,
            lang_up,
        )

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                '<int:pk>/generate-audio/',
                self.admin_site.admin_view(self.generate_audio_view),
                name='vaishnava_calendar_calendarobservancetranslation_generate_audio',
            ),
            path(
                '<int:pk>/audio-status/',
                self.admin_site.admin_view(self.audio_status_view),
                name='vaishnava_calendar_calendarobservancetranslation_audio_status',
            ),
        ]
        return custom + urls

    def generate_audio_view(self, request, pk):
        trans = self.get_object(request, pk)
        referer = request.META.get('HTTP_REFERER')
        fallback_url = (
            reverse('admin:vaishnava_calendar_calendarobservance_change', args=[trans.observance_id])
            if (trans and trans.observance_id)
            else reverse('admin:vaishnava_calendar_calendarobservance_changelist')
        )
        redirect_to = referer or fallback_url

        if trans is None:
            messages.error(request, 'Calendar observance translation not found.')
            return HttpResponseRedirect(redirect_to)

        if not ((trans.description and trans.description.strip()) or (trans.title and trans.title.strip())):
            messages.error(request, f'Cannot generate audio: [{trans.language_code.upper()}] translation has no text.')
            return HttpResponseRedirect(redirect_to)

        job_key = job_key_for_observance_translation(trans.pk)
        current_job = read_job_status(job_key)
        if current_job and current_job.get('status') == 'running':
            messages.info(
                request,
                f'Audio (.m4a) generation is already running for "{trans.title}" [{trans.language_code.upper()}].',
            )
            return HttpResponseRedirect(redirect_to)

        write_job_status(job_key, {
            'status': 'running',
            'chunk': 0,
            'total_chunks': 0,
            'observance_id': trans.observance_id,
            'language': (trans.language_code or 'en').lower(),
        })

        worker_script = Path(__file__).resolve().parent / 'tts_worker.py'
        log_dir = Path('/tmp/askharekrishna_tts_status')
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(log_dir / f"{job_key}.log", 'ab')
        subprocess.Popen(
            [sys.executable, str(worker_script), '--translation-id', str(trans.pk)],
            cwd=str(worker_script.parent.parent),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

        messages.success(
            request,
            f'🔊 Started generating .m4a audio for "{trans.title}" [{trans.language_code.upper()}]. '
            f'This page will update automatically as soon as the .m4a file is ready!',
        )
        return HttpResponseRedirect(redirect_to)

    def audio_status_view(self, request, pk):
        job = read_job_status(job_key_for_observance_translation(pk))
        if not job:
            return JsonResponse({'status': 'idle'})
        return JsonResponse(job)
