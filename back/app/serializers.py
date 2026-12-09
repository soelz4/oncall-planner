from rest_framework import serializers

from app.names import canonical_name


class PersonNameField(serializers.CharField):
    def to_internal_value(self, data):
        value = canonical_name(super().to_internal_value(data))
        if not value and not self.allow_blank:
            self.fail("blank")
        return value


class RoleMembersSerializer(serializers.DictField):
    def __init__(self, *args, allow_blank=False, trim_whitespace=True, **kwargs):
        kwargs.setdefault("child", serializers.ListField(
            child=PersonNameField(allow_blank=allow_blank, trim_whitespace=trim_whitespace),
            allow_empty=True,
        ))
        super().__init__(*args, **kwargs)


class PeriodSerializer(serializers.Serializer):
    team_id = serializers.CharField(required=False, default="infra", max_length=80)
    year = serializers.IntegerField(min_value=1300, max_value=1499)
    month = serializers.IntegerField(min_value=1, max_value=12)
    day = serializers.IntegerField(min_value=1, max_value=31)
    count = serializers.IntegerField(min_value=1, max_value=31)


class SuggestSerializer(PeriodSerializer):
    holidays = serializers.ListField(child=serializers.CharField(), required=False, default=list)
    users = RoleMembersSerializer()
    monitoring_options = serializers.JSONField(required=False, default=dict)


class SubmitSerializer(SuggestSerializer):
    assignments = RoleMembersSerializer()
    notes = serializers.ListField(child=serializers.CharField(max_length=500), max_length=500, required=False, default=list)
    availability_version = serializers.IntegerField(min_value=0, required=False, default=0)


class UploadRequestSerializer(PeriodSerializer):
    workbook = serializers.FileField()
    monitoring_options = serializers.JSONField(required=False, default=dict)


class ExportSerializer(PeriodSerializer):
    l1 = serializers.ListField(child=PersonNameField(), required=False, default=list)
    l2 = serializers.ListField(child=PersonNameField(), required=False, default=list)
    users = RoleMembersSerializer(required=False, allow_null=True, default=None)
    assignments = RoleMembersSerializer(required=False, allow_blank=True, default=dict)
    monitoring_options = serializers.JSONField(required=False, default=dict)


class MemberSerializer(serializers.Serializer):
    first_name = PersonNameField(min_length=1, max_length=100)
    last_name = PersonNameField(required=False, allow_blank=True, default="", max_length=160)
    country_code = serializers.CharField(required=False, default="+98", max_length=8)
    phone = serializers.CharField(required=False, allow_blank=True, default="", max_length=24)
    email = serializers.EmailField(required=False, allow_blank=True, default="", max_length=160)
    is_admin = serializers.BooleanField(required=False, default=False)


class TeamMembersSerializer(serializers.Serializer):
    l1 = MemberSerializer(many=True, allow_empty=False)
    l2 = MemberSerializer(many=True, required=False, default=list)
    planners = MemberSerializer(many=True, required=False, default=list)


class MonitoringTeamMembersSerializer(serializers.Serializer):
    cm = MemberSerializer(many=True, allow_empty=False)
    cbs = MemberSerializer(many=True, allow_empty=False)
    crm = MemberSerializer(many=True, allow_empty=False)
    internal = MemberSerializer(many=True, allow_empty=False)
    planners = MemberSerializer(many=True, required=False, default=list)


class ScheduleDraftSerializer(PeriodSerializer):
    assignments = RoleMembersSerializer(allow_blank=True, trim_whitespace=False)
    notes = serializers.ListField(child=serializers.CharField(max_length=500), max_length=500, required=False, default=list)
    holidays = serializers.ListField(child=serializers.CharField(), required=False, default=list)
    monitoring_options = serializers.JSONField(required=False, default=dict)
    availability_version = serializers.IntegerField(min_value=0, required=False, default=0)


class MonitoringPairSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("together", "apart"))
    first = PersonNameField(max_length=220)
    second = PersonNameField(max_length=220)
    date = serializers.RegexField(r"^\d{4}/\d{2}/\d{2}$", required=False, allow_blank=True, default="")
    shift = serializers.ChoiceField(choices=("all", "morning", "night"), required=False, default="all")


class MonitoringOptionsSerializer(serializers.Serializer):
    use_history = serializers.BooleanField(required=False, default=True)
    pairs = MonitoringPairSerializer(many=True, required=False, default=list)


class ReviewSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=("approved", "rejected"))
    explanation = serializers.CharField(required=False, allow_blank=True, default="", max_length=600)


class RequestIdsSerializer(serializers.Serializer):
    request_ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)


class MattermostSendSerializer(RequestIdsSerializer):
    channel_id = serializers.CharField(required=False, max_length=128)


class AvailabilityNoteSerializer(serializers.Serializer):
    team_id = serializers.CharField(required=False, default="infra", max_length=80)
    member_name = PersonNameField(min_length=1, max_length=220)
    year = serializers.IntegerField(min_value=1300, max_value=1499)
    month = serializers.IntegerField(min_value=1, max_value=12)
    day = serializers.IntegerField(min_value=1, max_value=31)
    shift = serializers.ChoiceField(choices=("all", "morning", "night"), required=False, default="all")
    kind = serializers.ChoiceField(choices=("unavailable", "preferred"), required=False, default="unavailable")
    description = serializers.CharField(required=False, allow_blank=True, default="", max_length=800)

    def validate(self, data):
        if data["kind"] == "unavailable" and not data["description"].strip():
            raise serializers.ValidationError("توضیح عدم آنکالی الزامی است.")
        return data


class HolidayOverrideSerializer(serializers.Serializer):
    date = serializers.RegexField(r"^\d{4}/\d{2}/\d{2}$")
    is_holiday = serializers.BooleanField()
