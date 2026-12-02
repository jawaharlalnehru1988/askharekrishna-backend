from django.db import models


class Subscriber(models.Model):
    name = models.CharField(max_length=150)
    email = models.EmailField(max_length=254, blank=True, null=True, unique=True)
    phone_number = models.CharField(max_length=20, blank=True, null=True, unique=True)
    picture = models.URLField(max_length=500, blank=True, default='')
    google_id = models.CharField(max_length=255, blank=True, null=True, unique=True)
    language = models.CharField(max_length=80, blank=True, default='en')
    place = models.CharField(max_length=120, blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['email'], name='subscriber_email_idx'),
            models.Index(fields=['phone_number'], name='subscriber_phone_idx'),
            models.Index(fields=['google_id'], name='subscriber_google_idx'),
            models.Index(fields=['language'], name='subscriber_language_idx'),
        ]
        verbose_name = 'Subscriber'
        verbose_name_plural = 'Subscribers'

    def __str__(self):
        return f"{self.name} ({self.email or self.phone_number or 'Subscriber'})"


class SubscriberQuizAttempt(models.Model):
    QUIZ_TYPE_CHOICES = [
        ('pooja_vidhi', 'Pooja Vidhi'),
        ('story', 'Story'),
        ('debate', 'Debate'),
    ]

    subscriber = models.ForeignKey(
        Subscriber,
        on_delete=models.CASCADE,
        related_name='quiz_attempts',
    )
    article_id = models.PositiveIntegerField()
    article_title = models.CharField(max_length=255)
    quiz_type = models.CharField(max_length=32, choices=QUIZ_TYPE_CHOICES, default='pooja_vidhi')
    score = models.PositiveIntegerField()
    total_questions = models.PositiveIntegerField()
    attempt_number = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['subscriber', 'quiz_type', 'article_id'], name='quiz_attempt_lookup_idx'),
            models.Index(fields=['created_at'], name='quiz_attempt_created_idx'),
        ]
        verbose_name = 'Subscriber Quiz Attempt'
        verbose_name_plural = 'Subscriber Quiz Attempts'

    def __str__(self):
        identifier = self.subscriber.email or self.subscriber.phone_number or self.subscriber.name
        return f"{identifier} | {self.quiz_type} | {self.article_title} | {self.score}/{self.total_questions}"


class ProgramAnnouncement(models.Model):
    LANGUAGE_CHOICES = [
        ('all', 'All Languages'),
        ('ta', 'Tamil (ta)'),
        ('en', 'English (en)'),
        ('hi', 'Hindi (hi)'),
        ('kn', 'Kannada (kn)'),
        ('te', 'Telugu (te)'),
        ('ml', 'Malayalam (ml)'),
        ('bn', 'Bengali (bn)'),
    ]

    title = models.CharField(max_length=255)
    description = models.TextField()
    program_date = models.DateTimeField(blank=True, null=True, help_text='Date and time of the upcoming program')
    venue_or_mode = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text='e.g. Online (Zoom / YouTube Live) or Temple / City Venue',
    )
    join_url = models.URLField(
        max_length=500,
        blank=True,
        default='',
        help_text='Optional Zoom, YouTube Live, Google Meet, or Registration link',
    )
    poster_image = models.ImageField(upload_to='program_posters/', blank=True, null=True)
    target_language = models.CharField(max_length=16, choices=LANGUAGE_CHOICES, default='all')
    target_place = models.CharField(
        max_length=120,
        blank=True,
        default='',
        help_text='Leave blank for all locations, or enter a city/region filter (e.g. Chennai)',
    )
    is_published = models.BooleanField(
        default=True,
        help_text='Published programs are displayed on the website Dashboard',
    )
    email_sent_at = models.DateTimeField(blank=True, null=True)
    email_sent_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['program_date', '-created_at']
        verbose_name = 'Program Announcement'
        verbose_name_plural = 'Program Announcements'

    def __str__(self):
        return f"{self.title} ({self.target_language})"

    def get_matching_subscribers(self):
        qs = Subscriber.objects.filter(is_active=True)
        if self.target_language and self.target_language != 'all':
            qs = qs.filter(language__iexact=self.target_language)
        if self.target_place and self.target_place.strip():
            qs = qs.filter(place__icontains=self.target_place.strip())
        return qs


class ProgramRSVP(models.Model):
    program = models.ForeignKey(
        ProgramAnnouncement,
        on_delete=models.CASCADE,
        related_name='rsvps',
    )
    subscriber = models.ForeignKey(
        Subscriber,
        on_delete=models.CASCADE,
        related_name='program_rsvps',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['program', 'subscriber'], name='uq_program_rsvp'),
        ]
        verbose_name = 'Program RSVP'
        verbose_name_plural = 'Program RSVPs'

    def __str__(self):
        return f"{self.subscriber.name} -> {self.program.title}"
