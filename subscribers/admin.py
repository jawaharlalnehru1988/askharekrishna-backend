import csv
from urllib.parse import quote
from django.conf import settings
from django.contrib import admin, messages
from django.core.mail import EmailMultiAlternatives
from django.core.signing import TimestampSigner
from django.http import HttpResponse
from django.utils import timezone
from django.utils.html import escape
from .models import Subscriber, SubscriberQuizAttempt, ProgramAnnouncement, ProgramRSVP


def _normalize_whatsapp_digits(raw_phone: str) -> str:
    digits = ''.join(ch for ch in (raw_phone or '') if ch.isdigit())
    if len(digits) == 10:
        return f"91{digits}"
    return digits


@admin.register(Subscriber)
class SubscriberAdmin(admin.ModelAdmin):
    list_display = ('name', 'email', 'phone_number', 'language', 'place', 'is_active', 'created_at')
    list_filter = ('is_active', 'language', 'place', 'created_at')
    search_fields = ('name', 'email', 'phone_number', 'language', 'place', 'google_id')
    readonly_fields = ('created_at', 'updated_at')
    actions = ['export_as_csv', 'export_as_vcard', 'export_whatsapp_links']

    @admin.action(description='Export selected subscribers to CSV (Excel / Email Tools)')
    def export_as_csv(self, request, queryset):
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        response['Content-Disposition'] = 'attachment; filename="askharekrishna_subscribers.csv"'
        writer = csv.writer(response)
        writer.writerow(['Name', 'Email', 'Phone Number', 'WhatsApp Number', 'Language', 'Place', 'Active', 'Joined'])
        for sub in queryset:
            wa_digits = _normalize_whatsapp_digits(sub.phone_number or '')
            writer.writerow([
                sub.name,
                sub.email or '',
                sub.phone_number or '',
                f"+{wa_digits}" if wa_digits else '',
                sub.language,
                sub.place,
                'Yes' if sub.is_active else 'No',
                sub.created_at.strftime('%Y-%m-%d %H:%M'),
            ])
        return response

    @admin.action(description='Export selected subscribers to vCard (.vcf for WhatsApp / Google Contacts)')
    def export_as_vcard(self, request, queryset):
        lines = []
        count = 0
        for sub in queryset:
            wa_digits = _normalize_whatsapp_digits(sub.phone_number or '')
            if not wa_digits and not sub.email:
                continue
            count += 1
            safe_name = (sub.name or 'Devotee').replace('\n', ' ').replace(';', ' ').strip()
            note = f"AskHareKrishna Subscriber | Lang: {sub.language} | Place: {sub.place or 'N/A'}"
            lines.append('BEGIN:VCARD')
            lines.append('VERSION:3.0')
            lines.append(f'FN:{safe_name} (AHK)')
            lines.append(f'N:{safe_name};;;;')
            if wa_digits:
                lines.append(f'TEL;TYPE=CELL:+{wa_digits}')
            if sub.email:
                lines.append(f'EMAIL;TYPE=INTERNET:{sub.email}')
            lines.append(f'NOTE:{note}')
            lines.append('END:VCARD')
        response = HttpResponse('\r\n'.join(lines), content_type='text/vcard; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="askharekrishna_contacts_{count}.vcf"'
        return response

    @admin.action(description='Export WhatsApp Click-to-Chat Links (.csv)')
    def export_whatsapp_links(self, request, queryset):
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        response['Content-Disposition'] = 'attachment; filename="askharekrishna_whatsapp_links.csv"'
        writer = csv.writer(response)
        writer.writerow(['Name', 'Phone', 'Language', 'Place', 'WhatsApp Direct Link'])
        for sub in queryset:
            wa_digits = _normalize_whatsapp_digits(sub.phone_number or '')
            if not wa_digits:
                continue
            msg = quote(f"Hare Krishna {sub.name}! Greetings from Ask Hare Krishna (https://askharekrishna.com).")
            writer.writerow([
                sub.name,
                f"+{wa_digits}",
                sub.language,
                sub.place,
                f"https://wa.me/{wa_digits}?text={msg}",
            ])
        return response


@admin.register(ProgramAnnouncement)
class ProgramAnnouncementAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'program_date',
        'target_language',
        'target_place',
        'is_published',
        'matching_subscribers_count',
        'rsvp_count',
        'email_sent_count',
        'email_sent_at',
    )
    list_filter = ('is_published', 'target_language', 'created_at')
    search_fields = ('title', 'description', 'venue_or_mode', 'target_place')
    readonly_fields = ('email_sent_at', 'email_sent_count', 'created_at', 'updated_at')
    actions = ['send_program_emails', 'export_whatsapp_invite_links']

    def matching_subscribers_count(self, obj):
        return obj.get_matching_subscribers().count()
    matching_subscribers_count.short_description = 'Target Subscribers'

    def rsvp_count(self, obj):
        return obj.rsvps.count()
    rsvp_count.short_description = 'RSVPs'

    @admin.action(description='Send Email Notification to Matching Active Subscribers')
    def send_program_emails(self, request, queryset):
        if not getattr(settings, 'EMAIL_HOST', ''):
            self.message_user(
                request,
                'SMTP email is not configured yet. Please add EMAIL_HOST, EMAIL_PORT, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, and DEFAULT_FROM_EMAIL to .env.production and restart gunicorn-askharekrishna.service.',
                level=messages.WARNING,
            )
            return

        signer = TimestampSigner(salt='subscriber-unsubscribe')
        total_sent = 0
        for program in queryset:
            recipients = program.get_matching_subscribers().exclude(email__isnull=True).exclude(email='')
            sent_for_program = 0
            date_str = timezone.localtime(program.program_date).strftime('%d %b %Y, %I:%M %p IST') if program.program_date else 'TBA'
            for sub in recipients:
                unsub_token = signer.sign(str(sub.pk))
                unsub_url = f"https://api.askharekrishna.com/api/subscribers/unsubscribe/?token={quote(unsub_token)}"
                subject = f"Hare Krishna! Upcoming Program: {program.title}"
                text_body = (
                    f"Hare Krishna {sub.name},\n\n"
                    f"You are warmly invited to our upcoming program:\n\n"
                    f"{program.title}\n"
                    f"Date & Time: {date_str}\n"
                    f"{f'Venue / Mode: {program.venue_or_mode}\n' if program.venue_or_mode else ''}"
                    f"\n{program.description}\n\n"
                    f"{f'Join / Register Link: {program.join_url}\n\n' if program.join_url else ''}"
                    f"View on Dashboard: https://askharekrishna.com/dashboard?lang={sub.language or 'en'}\n\n"
                    f"Your servant,\nAsk Hare Krishna\n\n"
                    f"To unsubscribe from program emails: {unsub_url}"
                )
                html_body = (
                    f"<div style='font-family:sans-serif;max-width:600px;margin:0 auto;padding:24px;border:1px solid #f0e6d2;border-radius:16px;background:#fffdf8;'>"
                    f"<p style='color:#d97706;font-weight:bold;letter-spacing:1px;text-transform:uppercase;font-size:12px;'>Ask Hare Krishna • Upcoming Program</p>"
                    f"<h2 style='color:#1f1910;margin-top:4px;'>{escape(program.title)}</h2>"
                    f"<p>Hare Krishna <strong>{escape(sub.name)}</strong>,</p>"
                    f"<p style='line-height:1.6;color:#333;'>{escape(program.description).replace(chr(10), '<br>')}</p>"
                    f"<div style='background:#fef7e6;padding:16px;border-radius:12px;margin:18px 0;'>"
                    f"<p style='margin:4px 0;'><strong>Date &amp; Time:</strong> {escape(date_str)}</p>"
                    f"{f'<p style=\"margin:4px 0;\"><strong>Venue / Mode:</strong> {escape(program.venue_or_mode)}</p>' if program.venue_or_mode else ''}"
                    f"</div>"
                    f"{f'<p style=\"margin:20px 0;\"><a href=\"{escape(program.join_url)}\" style=\"background:#f59e0b;color:#000;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:bold;display:inline-block;\">Join / Register Now</a></p>' if program.join_url else ''}"
                    f"<p style='margin-top:20px;font-size:13px;color:#555;'>Visit your <a href='https://askharekrishna.com/dashboard?lang={escape(sub.language or 'en')}'>Ask Hare Krishna Dashboard</a> to RSVP.</p>"
                    f"<hr style='border:none;border-top:1px solid #eee;margin:24px 0;'>"
                    f"<p style='font-size:11px;color:#888;'>If you no longer wish to receive program announcements, <a href='{escape(unsub_url)}'>click here to unsubscribe</a>.</p>"
                    f"</div>"
                )
                try:
                    msg = EmailMultiAlternatives(
                        subject=subject,
                        body=text_body,
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        to=[sub.email],
                    )
                    msg.attach_alternative(html_body, 'text/html')
                    msg.send(fail_silently=False)
                    sent_for_program += 1
                    total_sent += 1
                except Exception as exc:
                    self.message_user(request, f"Failed sending to {sub.email}: {exc}", level=messages.ERROR)

            if sent_for_program > 0:
                program.email_sent_at = timezone.now()
                program.email_sent_count += sent_for_program
                program.save(update_fields=['email_sent_at', 'email_sent_count'])

        self.message_user(
            request,
            f"Successfully sent {total_sent} program notification email(s).",
            level=messages.SUCCESS if total_sent > 0 else messages.INFO,
        )

    @admin.action(description='Download Personalized WhatsApp Invitation Links (.csv)')
    def export_whatsapp_invite_links(self, request, queryset):
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        response['Content-Disposition'] = 'attachment; filename="program_whatsapp_invites.csv"'
        writer = csv.writer(response)
        writer.writerow(['Program', 'Subscriber Name', 'Phone', 'Language', 'Place', 'Click-to-Send WhatsApp Link'])
        for program in queryset:
            date_str = timezone.localtime(program.program_date).strftime('%d %b %Y, %I:%M %p IST') if program.program_date else ''
            subs = program.get_matching_subscribers().exclude(phone_number__isnull=True).exclude(phone_number='')
            for sub in subs:
                wa_digits = _normalize_whatsapp_digits(sub.phone_number or '')
                if not wa_digits:
                    continue
                msg_parts = [
                    f"Hare Krishna {sub.name}!",
                    f"You are warmly invited to: *{program.title}*",
                ]
                if date_str:
                    msg_parts.append(f"Date & Time: {date_str}")
                if program.venue_or_mode:
                    msg_parts.append(f"Venue/Mode: {program.venue_or_mode}")
                if program.description:
                    msg_parts.append(program.description[:300])
                if program.join_url:
                    msg_parts.append(f"Join / Register: {program.join_url}")
                msg_parts.append(f"Dashboard: https://askharekrishna.com/dashboard?lang={sub.language or 'en'}")
                wa_link = f"https://wa.me/{wa_digits}?text={quote(chr(10).join(msg_parts))}"
                writer.writerow([program.title, sub.name, f"+{wa_digits}", sub.language, sub.place, wa_link])
        return response


@admin.register(ProgramRSVP)
class ProgramRSVPAdmin(admin.ModelAdmin):
    list_display = ('program', 'subscriber', 'subscriber_phone', 'subscriber_email', 'created_at')
    list_filter = ('program', 'created_at')
    search_fields = ('program__title', 'subscriber__name', 'subscriber__phone_number', 'subscriber__email')
    readonly_fields = ('created_at',)

    def subscriber_phone(self, obj):
        return obj.subscriber.phone_number or '-'
    subscriber_phone.short_description = 'Phone'

    def subscriber_email(self, obj):
        return obj.subscriber.email or '-'
    subscriber_email.short_description = 'Email'


@admin.register(SubscriberQuizAttempt)
class SubscriberQuizAttemptAdmin(admin.ModelAdmin):
    list_display = (
        'subscriber',
        'quiz_type',
        'article_id',
        'article_title',
        'score',
        'total_questions',
        'attempt_number',
        'created_at',
    )
    list_filter = ('quiz_type', 'created_at')
    search_fields = ('subscriber__phone_number', 'subscriber__name', 'article_title')
    readonly_fields = ('created_at',)
