# evangelist/forms.py

from decimal import Decimal

from django import forms
from django.forms import inlineformset_factory
from django.utils import timezone

from .models import EvangelistReport, ElderDuty, PledgePayment
from leaders.models import Leader
from members.models import ChurchMember
from settings.models import Year, OutStation
from finance.models import (
    Pledge,
    Offerings,
    DonationItemFund,
    SpecialContribution,
    OfferingCategory,
)


# =========================
# Shared helpers
# =========================
INPUT_CLS = "form-control"

TEXT_INPUT_STYLE = {
    "class": INPUT_CLS,
}

TEXTAREA_STYLE = {
    "class": INPUT_CLS,
    "rows": 3,
}

SELECT_STYLE = {
    "class": INPUT_CLS,
}

DATE_STYLE = {
    "class": INPUT_CLS,
    "type": "date",
}

NUMBER_STYLE = {
    "class": INPUT_CLS,
    "step": "0.01",
}


MONTH_CHOICES = [
    ("January", "January"),
    ("February", "February"),
    ("March", "March"),
    ("April", "April"),
    ("May", "May"),
    ("June", "June"),
    ("July", "July"),
    ("August", "August"),
    ("September", "September"),
    ("October", "October"),
    ("November", "November"),
    ("December", "December"),
]


def get_current_year():
    return Year.objects.filter(is_current=True).first()


def member_label(member):
    phone = getattr(member, "phone_number", "") or "N/A"
    return f"{member.full_name} - {phone}"


def outstation_label(outstation):
    location = getattr(outstation, "location", "") or "N/A"
    return f"{outstation.name} - {location}"


def get_user_church_member(user):
    """
    Try to get the linked ChurchMember using common relation names.
    """
    for attr in ("church_member", "member", "churchmember", "church_member_user"):
        church_member = getattr(user, attr, None)
        if church_member:
            return church_member
    return None


def get_evangelist_members_queryset(user):
    """
    Show only active members from the evangelist's own street/address.
    Superuser can still see all active members.
    """
    base_qs = ChurchMember.objects.filter(status="Active").order_by("full_name")

    if not user or not getattr(user, "is_authenticated", False):
        return ChurchMember.objects.none()

    if user.is_superuser:
        return base_qs

    church_member = get_user_church_member(user)
    if not church_member:
        return ChurchMember.objects.none()

    street = (getattr(church_member, "address", "") or "").strip()
    if not street:
        return ChurchMember.objects.none()

    return base_qs.filter(address__iexact=street)


def include_member_in_queryset(queryset, member):
    """
    Keep the current instance member selectable during edit,
    even if that member is now inactive or outside the default queryset.
    """
    if member and getattr(member, "pk", None):
        return (queryset | ChurchMember.objects.filter(pk=member.pk)).distinct().order_by("full_name")
    return queryset


def include_outstation_in_queryset(queryset, outstation):
    """
    Keep the current instance outstation selectable during edit.
    """
    if outstation and getattr(outstation, "pk", None):
        return (queryset | OutStation.objects.filter(pk=outstation.pk)).distinct().order_by("name")
    return queryset


# =========================
# Evangelist Report
# =========================
class EvangelistReportForm(forms.ModelForm):
    """Main evangelist report form."""

    class Meta:
        model = EvangelistReport
        fields = [
            "date_given",
            "children_count",
            "adults_count",
            "count_10000",
            "count_5000",
            "count_2000",
            "count_1000",
            "count_500",
            "count_200",
            "count_100",
            "count_50",
        ]
        widgets = {
            "date_given": forms.DateInput(attrs=DATE_STYLE),
            "children_count": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "Children count"}
            ),
            "adults_count": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "Adults count"}
            ),
            "count_10000": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "10,000 notes"}
            ),
            "count_5000": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "5,000 notes"}
            ),
            "count_2000": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "2,000 notes"}
            ),
            "count_1000": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "1,000 notes"}
            ),
            "count_500": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "500 coins"}
            ),
            "count_200": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "200 coins"}
            ),
            "count_100": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "100 coins"}
            ),
            "count_50": forms.NumberInput(
                attrs={**NUMBER_STYLE, "placeholder": "50 coins"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        if not self.instance.pk:
            self.fields["date_given"].initial = timezone.localdate()

        self.fields["date_given"].label = "Date Given"
        self.fields["children_count"].label = "Children"
        self.fields["adults_count"].label = "Adults"

    def clean(self):
        cleaned = super().clean()

        numeric_fields = [
            "children_count",
            "adults_count",
            "count_10000",
            "count_5000",
            "count_2000",
            "count_1000",
            "count_500",
            "count_200",
            "count_100",
            "count_50",
        ]

        for field in numeric_fields:
            value = cleaned.get(field)
            if value is not None and value < 0:
                self.add_error(field, "Value cannot be negative.")

        return cleaned


class ElderDutyForm(forms.ModelForm):
    """Single elder-on-duty row."""

    elder = forms.ModelChoiceField(
        queryset=Leader.objects.filter(occupation="Elder").select_related("church_member").order_by("church_member__full_name"),
        label="Elder on duty",
        widget=forms.Select(attrs=SELECT_STYLE),
    )

    class Meta:
        model = ElderDuty
        fields = ["elder"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["elder"].empty_label = "Select elder"


ElderDutyFormSet = inlineformset_factory(
    parent_model=EvangelistReport,
    model=ElderDuty,
    form=ElderDutyForm,
    extra=1,
    can_delete=False,
)


# =========================
# Evangelist -> Finance : Pledge
# =========================
class EvangelistPledgeForm(forms.ModelForm):
    member = forms.ModelChoiceField(
        queryset=ChurchMember.objects.none(),
        widget=forms.Select(attrs=SELECT_STYLE),
        help_text="Select the member making the pledge.",
    )

    month = forms.ChoiceField(
        choices=MONTH_CHOICES,
        widget=forms.Select(attrs=SELECT_STYLE),
    )

    date_given = forms.DateField(
        widget=forms.DateInput(attrs=DATE_STYLE),
    )

    envelope_number = forms.CharField(
        max_length=50,
        widget=forms.TextInput(
            attrs={**TEXT_INPUT_STYLE, "placeholder": "Enter envelope number"}
        ),
    )

    pledge_amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        widget=forms.NumberInput(
            attrs={**NUMBER_STYLE, "placeholder": "Enter pledge amount"}
        ),
    )

    pledge_for_construction = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        widget=forms.NumberInput(
            attrs={**NUMBER_STYLE, "placeholder": "Optional construction amount"}
        ),
    )

    class Meta:
        model = Pledge
        fields = [
            "member",
            "envelope_number",
            "pledge_amount",
            "pledge_for_construction",
            "month",
            "date_given",
        ]

    def __init__(self, *args, **kwargs):
        self.request_user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        allowed_members = get_evangelist_members_queryset(self.request_user)
        current_member = getattr(self.instance, "member", None)

        self.fields["member"].label_from_instance = member_label
        self.fields["member"].queryset = include_member_in_queryset(
            allowed_members,
            current_member,
        )
        self.fields["member"].empty_label = "Select member"

        if not self.instance.pk:
            self.fields["month"].initial = timezone.localdate().strftime("%B")
            self.fields["date_given"].initial = timezone.localdate()

    def clean_member(self):
        member = self.cleaned_data.get("member")
        instance_member = getattr(self.instance, "member", None)

        if not member:
            return member

        if instance_member and member.pk == instance_member.pk:
            return member

        allowed_ids = set(
            get_evangelist_members_queryset(self.request_user).values_list("id", flat=True)
        )

        if member.id not in allowed_ids:
            raise forms.ValidationError(
                "You can only select members from your assigned street."
            )

        return member

    def clean_pledge_amount(self):
        value = self.cleaned_data.get("pledge_amount")

        if value is None:
            raise forms.ValidationError("Pledge amount is required.")

        if value <= 0:
            raise forms.ValidationError("Pledge amount must be greater than zero.")

        return value

    def clean_pledge_for_construction(self):
        value = self.cleaned_data.get("pledge_for_construction")
        if value in ("", None):
            return None
        if value < 0:
            raise forms.ValidationError("Construction amount cannot be negative.")
        return value


class PledgePaymentForm(forms.ModelForm):
    payment_date = forms.DateField(
        widget=forms.DateInput(attrs=DATE_STYLE),
        required=True,
    )

    amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(
            attrs={**NUMBER_STYLE, "placeholder": "Enter amount paid"}
        ),
    )

    note = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={**TEXTAREA_STYLE, "placeholder": "Optional note"}
        ),
    )

    class Meta:
        model = PledgePayment
        fields = ["amount", "payment_date", "note"]

    def __init__(self, *args, **kwargs):
        self.pledge = kwargs.pop("pledge", None)
        super().__init__(*args, **kwargs)

        if not self.instance.pk:
            self.fields["payment_date"].initial = timezone.localdate()

    def clean_amount(self):
        value = self.cleaned_data.get("amount")

        if value is None:
            raise forms.ValidationError("Amount is required.")

        if value <= 0:
            raise forms.ValidationError("Amount must be greater than zero.")

        return value

    def clean(self):
        cleaned = super().clean()
        amount = cleaned.get("amount")

        if not self.pledge or not amount:
            return cleaned

        payments_qs = self.pledge.pledge_payments.all()

        if self.instance.pk:
            payments_qs = payments_qs.exclude(pk=self.instance.pk)

        existing_paid = sum(
            ((payment.amount or Decimal("0.00")) for payment in payments_qs),
            Decimal("0.00"),
        )

        total_pledge = (
            (self.pledge.pledge_amount or Decimal("0.00"))
            + (self.pledge.pledge_for_construction or Decimal("0.00"))
        )

        remaining = total_pledge - existing_paid
        if remaining < 0:
            remaining = Decimal("0.00")

        if remaining <= 0:
            raise forms.ValidationError(
                "This pledge has already been fully paid."
            )

        if amount > remaining:
            self.add_error(
                "amount",
                f"Amount exceeds remaining balance of Tsh {remaining:.2f}."
            )

        return cleaned


# =========================
# Evangelist -> Finance : Offering
# =========================
class EvangelistOfferingForm(forms.ModelForm):
    collected_by = forms.ModelChoiceField(
        queryset=ChurchMember.objects.none(),
        widget=forms.Select(attrs=SELECT_STYLE),
        help_text="Select the member who collected this offering.",
    )

    date_given = forms.DateField(
        widget=forms.DateInput(attrs=DATE_STYLE),
        required=False,
    )

    service_time = forms.ChoiceField(
        choices=Offerings.SERVICE_TIME_CHOICES,
        widget=forms.Select(attrs=SELECT_STYLE),
    )

    amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        widget=forms.NumberInput(
            attrs={**NUMBER_STYLE, "placeholder": "Enter offering amount"}
        ),
    )

    mass_name = forms.CharField(
        widget=forms.TextInput(
            attrs={**TEXT_INPUT_STYLE, "placeholder": "Enter mass/service name"}
        ),
    )

    offering_category = forms.ModelChoiceField(
        queryset=OfferingCategory.objects.all().order_by("name"),
        widget=forms.Select(attrs=SELECT_STYLE),
        help_text="Select offering category.",
    )

    outstation = forms.ModelChoiceField(
        queryset=OutStation.objects.all().order_by("name"),
        widget=forms.Select(attrs=SELECT_STYLE),
        help_text="Select the outstation/service point where this offering belongs.",
    )

    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={**TEXTAREA_STYLE, "placeholder": "Optional notes"}
        ),
    )

    class Meta:
        model = Offerings
        fields = [
            "date_given",
            "service_time",
            "amount",
            "collected_by",
            "mass_name",
            "offering_category",
            "notes",
            "outstation",
        ]

    def __init__(self, *args, **kwargs):
        self.request_user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        allowed_members = get_evangelist_members_queryset(self.request_user)
        current_collected_by = getattr(self.instance, "collected_by", None)

        self.fields["collected_by"].label_from_instance = member_label
        self.fields["collected_by"].queryset = include_member_in_queryset(
            allowed_members,
            current_collected_by,
        )
        self.fields["collected_by"].empty_label = "Select member"

        self.fields["outstation"].label_from_instance = outstation_label

        if not self.instance.pk:
            self.fields["date_given"].initial = timezone.localdate()

        if self.request_user and getattr(self.request_user, "is_authenticated", False):
            church_member = get_user_church_member(self.request_user)
            user_outstation = getattr(church_member, "outstation", None) if church_member else None
            current_outstation = getattr(self.instance, "outstation", None)

            if user_outstation:
                limited_outstations = OutStation.objects.filter(pk=user_outstation.pk)
                limited_outstations = include_outstation_in_queryset(
                    limited_outstations,
                    current_outstation,
                )
                self.fields["outstation"].queryset = limited_outstations

                if not self.instance.pk:
                    self.fields["outstation"].initial = user_outstation

                self.fields["outstation"].empty_label = None

    def clean_collected_by(self):
        member = self.cleaned_data.get("collected_by")
        instance_member = getattr(self.instance, "collected_by", None)

        if not member:
            return member

        if instance_member and member.pk == instance_member.pk:
            return member

        allowed_ids = set(
            get_evangelist_members_queryset(self.request_user).values_list("id", flat=True)
        )

        if member.id not in allowed_ids:
            raise forms.ValidationError(
                "You can only select members from your assigned street."
            )

        return member

    def clean_amount(self):
        value = self.cleaned_data.get("amount")

        if value is None:
            raise forms.ValidationError("Amount is required.")

        if value <= 0:
            raise forms.ValidationError("Amount must be greater than zero.")

        return value


# =========================
# Evangelist -> Finance : Special Contribution
# =========================
class EvangelistSpecialContributionForm(forms.ModelForm):
    contribution_type = forms.ModelChoiceField(
        queryset=SpecialContribution.objects.all().order_by("name"),
        widget=forms.Select(attrs=SELECT_STYLE),
        help_text="Select the special contribution type.",
    )

    member = forms.ModelChoiceField(
        queryset=ChurchMember.objects.none(),
        required=False,
        widget=forms.Select(attrs=SELECT_STYLE),
        help_text="Choose member if donor is registered.",
    )

    donor_name = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={**TEXT_INPUT_STYLE, "placeholder": "Or enter donor name"}
        ),
    )

    amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(
            attrs={**NUMBER_STYLE, "placeholder": "Enter amount"}
        ),
    )

    date_given = forms.DateField(
        widget=forms.DateInput(attrs=DATE_STYLE),
        required=False,
    )

    note = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={**TEXTAREA_STYLE, "placeholder": "Optional notes"}
        ),
    )

    class Meta:
        model = DonationItemFund
        fields = [
            "contribution_type",
            "member",
            "donor_name",
            "amount",
            "date_given",
            "note",
        ]

    def __init__(self, *args, **kwargs):
        self.request_user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        allowed_members = get_evangelist_members_queryset(self.request_user)
        current_member = getattr(self.instance, "member", None)

        self.fields["member"].label_from_instance = member_label
        self.fields["member"].queryset = include_member_in_queryset(
            allowed_members,
            current_member,
        )
        self.fields["member"].empty_label = "Select member"
        self.fields["contribution_type"].empty_label = "Select contribution type"

        if not self.instance.pk:
            self.fields["date_given"].initial = timezone.localdate()

    def clean_member(self):
        member = self.cleaned_data.get("member")
        instance_member = getattr(self.instance, "member", None)

        if not member:
            return member

        if instance_member and member.pk == instance_member.pk:
            return member

        allowed_ids = set(
            get_evangelist_members_queryset(self.request_user).values_list("id", flat=True)
        )

        if member.id not in allowed_ids:
            raise forms.ValidationError(
                "You can only select members from your assigned street."
            )

        return member

    def clean_donor_name(self):
        return (self.cleaned_data.get("donor_name") or "").strip()

    def clean_amount(self):
        value = self.cleaned_data.get("amount")

        if value is None:
            raise forms.ValidationError("Amount is required.")

        if value <= 0:
            raise forms.ValidationError("Amount must be greater than zero.")

        return value

    def clean(self):
        cleaned = super().clean()

        member = cleaned.get("member")
        donor_name = cleaned.get("donor_name")
        amount = cleaned.get("amount")

        if not member and not donor_name:
            raise forms.ValidationError(
                "Choose a member or enter donor name."
            )

        if amount is not None and amount <= 0:
            self.add_error("amount", "Amount must be greater than zero.")

        return cleaned
