"""Store uploaded files (KYC documents) inside the database.

Used on Vercel when a database is connected but no S3/R2 bucket is configured,
so every function instance can read every document. Fine for demos and small
volumes; for production use private S3/R2 storage (see settings.py).
"""
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible


@deconstructible
class DatabaseStorage(Storage):
    def _model(self):
        from .models import StoredFile
        return StoredFile

    def _open(self, name, mode="rb"):
        obj = self._model().objects.get(name=name)
        return ContentFile(bytes(obj.content), name=name)

    def _save(self, name, content):
        self._model().objects.create(name=name, content=content.read(), size=content.size or 0)
        return name

    def exists(self, name):
        return self._model().objects.filter(name=name).exists()

    def delete(self, name):
        self._model().objects.filter(name=name).delete()

    def size(self, name):
        return self._model().objects.values_list("size", flat=True).get(name=name)

    def url(self, name):
        raise NotImplementedError("KYC files are served to staff through accounts.views.kyc_file only")
