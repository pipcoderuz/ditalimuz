from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("courses", "0006_copy_topic_files")]

    operations = [migrations.RemoveField(model_name="topic", name="attachment")]
