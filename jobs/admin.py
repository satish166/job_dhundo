from django.contrib import admin

from .models import ChatMessage, TrackedJob, UserProfile


@admin.register(TrackedJob)
class TrackedJobAdmin(admin.ModelAdmin):
    list_display = ('title', 'company', 'status', 'score', 'apply_phone', 'apply_email', 'source', 'followup_due', 'whatsapp_sent')
    list_filter = ('status', 'source', 'whatsapp_sent')
    search_fields = ('title', 'company', 'apply_email', 'apply_phone', 'job_location', 'reason')
    ordering = ('-updated_at',)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'email', 'phone', 'target_role', 'experience', 'location', 'updated_at')


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ('session_id', 'role', 'source', 'short_content', 'created_at')
    list_filter = ('role', 'source')
    search_fields = ('content', 'session_id')

    @admin.display(description='Content')
    def short_content(self, obj: ChatMessage) -> str:
        return obj.content[:75]
