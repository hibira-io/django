from django.db import models


class Article(models.Model):
    title = models.CharField(max_length=100)


class Tag(models.Model):
    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name="tags")
    name = models.CharField(max_length=30)


class Secret(models.Model):
    """Registered in the admin but excluded in some tests."""

    value = models.CharField(max_length=30)


class Unregistered(models.Model):
    value = models.CharField(max_length=30)
