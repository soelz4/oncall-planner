from django.db import migrations


def remove_synthetic_notes(apps, schema_editor):
    ScheduleNote = apps.get_model("app", "ScheduleNote")
    ScheduleNote.objects.filter(code="request").delete()


class Migration(migrations.Migration):
    dependencies = [("app", "0001_initial")]
    operations = [migrations.RunPython(remove_synthetic_notes, migrations.RunPython.noop)]
