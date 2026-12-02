from rest_framework.routers import DefaultRouter
from django.urls import path

from .views import (
    ProgramAnnouncementViewSet,
    SubscriberDashboardView,
    SubscriberQuizAttemptViewSet,
    SubscriberUnsubscribeView,
    SubscriberViewSet,
)


router = DefaultRouter()
router.register(r'subscribers', SubscriberViewSet, basename='subscriber')
router.register(r'subscriber-quiz-attempts', SubscriberQuizAttemptViewSet, basename='subscriber-quiz-attempt')
router.register(r'program-announcements', ProgramAnnouncementViewSet, basename='program-announcement')

urlpatterns = router.urls
urlpatterns += [
	path('subscriber-dashboard/', SubscriberDashboardView.as_view(), name='subscriber-dashboard'),
	path('subscribers/unsubscribe/', SubscriberUnsubscribeView.as_view(), name='subscriber-unsubscribe'),
]
