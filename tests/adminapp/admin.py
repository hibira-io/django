from django.contrib import admin

from .models import Article, Secret, Tag


class TagInline(admin.TabularInline):
    model = Tag
    extra = 0


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    inlines = [TagInline]
    list_display = ["title"]


@admin.register(Secret)
class SecretAdmin(admin.ModelAdmin):
    hibira_live = False
    hibira_lock = False
