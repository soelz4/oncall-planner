from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("app", "0002_remove_synthetic_request_notes")]
    operations = [
        migrations.AddField(
            model_name="oncallrequest",
            name="workbook_bytes",
            field=models.BinaryField(null=True),
        ),
    ]
