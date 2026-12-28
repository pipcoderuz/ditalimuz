from django.apps import AppConfig
from django.db.models.signals import post_save


class GamificationConfig(AppConfig):
    name = "gamification"

    def ready(self):
        from .services import new_course

        post_save.connect(new_course, sender="courses.Course", dispatch_uid="course_achievements")
