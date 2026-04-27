from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from finance.models import DonationItemFund, Offerings, Pledge
from settings.models import Year

from .models import PledgePayment

from .forms import (
    EvangelistOfferingForm,
    EvangelistPledgeForm,
    EvangelistSpecialContributionForm,
    PledgePaymentForm,
)


def _get_current_year():
    return Year.objects.filter(is_current=True).first()


def _get_user_church_member(user):
    """
    Jaribu kupata ChurchMember relation kwa majina tofauti ya relation.
    """
    for attr in ("church_member", "member", "churchmember", "church_member_user"):
        church_member = getattr(user, attr, None)
        if church_member:
            return church_member
    return None


def _sum_amount(queryset, field_name):
    return queryset.aggregate(total=Sum(field_name)).get("total") or Decimal("0.00")


def _safe_record_id(request):
    return request.GET.get("id") or request.GET.get("pk")


def _latest_or_none(queryset):
    return queryset.order_by("-date_given", "-id").first()


def _string_value(value):
    if value is None:
        return ""
    return str(value).strip()


def _get_first_non_empty(*values):
    for value in values:
        text = _string_value(value)
        if text:
            return text
    return ""


def _extract_name_from_related(obj):
    if not obj:
        return ""

    for attr in (
        "street_name",
        "mtaa",
        "street",
        "name",
        "title",
        "label",
        "area_name",
        "community_name",
    ):
        value = getattr(obj, attr, None)
        if value:
            return _string_value(value)

    return _string_value(obj)


def _resolve_street_name(user, church_member=None):
    """
    Jaribu kutafuta mtaa/street kutoka sehemu mbalimbali.
    Ikiwa hakuna field hiyo kwenye mfumo wako bado, itarudisha blank string.
    """
    possible_sources = []

    if church_member:
        possible_sources.append(church_member)

    possible_sources.append(user)

    for rel_name in (
        "evangelistprofile",
        "profile",
        "member_profile",
        "church_member",
        "member",
        "leader",
        "evangelist",
    ):
        rel_obj = getattr(user, rel_name, None)
        if rel_obj:
            possible_sources.append(rel_obj)

    direct_field_names = (
        "street_name",
        "street",
        "mtaa",
        "mtaa_name",
        "area_name",
        "community_name",
        "jumuiya",
        "location_name",
    )

    nested_rel_names = (
        "street",
        "mtaa",
        "area",
        "community",
        "jumuiya",
        "location",
        "outstation",
    )

    for source in possible_sources:
        for field_name in direct_field_names:
            value = getattr(source, field_name, None)
            if value:
                return _string_value(value)

        for rel_name in nested_rel_names:
            nested = getattr(source, rel_name, None)
            if nested:
                nested_name = _extract_name_from_related(nested)
                if nested_name:
                    return nested_name

    return ""


def _build_evangelist_tracking_payload(request):
    """
    Hii ndiyo data mpya ya tracking kwa records za finance.
    """
    user = request.user
    church_member = _get_user_church_member(user)

    evangelist_name = _get_first_non_empty(
        getattr(church_member, "full_name", None),
        user.get_full_name() if hasattr(user, "get_full_name") else "",
        getattr(user, "username", ""),
    )

    street_name = _resolve_street_name(user, church_member)

    return {
        "recorded_by_user": user,
        "evangelist_name": evangelist_name,
        "street_name": street_name,
        "church_member": church_member,
    }


def _apply_evangelist_tracking(instance, request):
    """
    Weka tracking fields kwenye model instance kama fields zipo.
    """
    payload = _build_evangelist_tracking_payload(request)

    if hasattr(instance, "recorded_by_user"):
        instance.recorded_by_user = payload["recorded_by_user"]

    if hasattr(instance, "evangelist_name"):
        instance.evangelist_name = payload["evangelist_name"]

    if hasattr(instance, "street_name"):
        instance.street_name = payload["street_name"]

    return payload


def _get_user_group_names(user):
    if not user.is_authenticated:
        return set()
    return {name.lower() for name in user.groups.values_list("name", flat=True)}


def _can_view_all_finance(user):
    """
    Superuser + baadhi ya roles za finance/chair waone records zote.
    Badili majina hapa kama group names zako ni tofauti.
    """
    if not user.is_authenticated:
        return False

    if user.is_superuser:
        return True

    privileged_groups = {
        "accountant",
        "muhasibu",
        "finance",
        "finance_chair",
        "finance chair",
        "chair",
        "treasurer",
        "secretary",
    }

    return bool(_get_user_group_names(user) & privileged_groups)


def _get_finance_base_querysets():
    pledges = Pledge.objects.select_related(
        "member",
        "year",
        "recorded_by_user",
    ).all()

    offerings = Offerings.objects.select_related(
        "collected_by",
        "recorded_by",
        "recorded_by_user",
        "offering_category",
        "outstation",
        "year",
    ).all()

    specials = DonationItemFund.objects.select_related(
        "member",
        "contribution_type",
        "year",
        "recorded_by_user",
    ).all()

    return pledges, offerings, specials


def _apply_scope_to_finance_querysets(pledges, offerings, specials, user):
    show_all = _can_view_all_finance(user)

    if not show_all:
        pledges = pledges.filter(recorded_by_user=user)
        offerings = offerings.filter(recorded_by_user=user)
        specials = specials.filter(recorded_by_user=user)

    return pledges, offerings, specials, show_all


def _apply_scope_to_single_queryset(queryset, user):
    if _can_view_all_finance(user):
        return queryset
    return queryset.filter(recorded_by_user=user)


def _combine_finance_rows(pledges, offerings, specials):
    rows = []

    for item in pledges:
        rows.append(
            {
                "type": "pledge",
                "label": "Pledge",
                "id": item.id,
                "member": getattr(item.member, "full_name", "N/A"),
                "amount": item.pledge_amount or Decimal("0.00"),
                "date": item.date_given,
                "evangelist_name": item.evangelist_name or "",
                "street_name": item.street_name or "",
            }
        )

    for item in offerings:
        rows.append(
            {
                "type": "offering",
                "label": "Offering",
                "id": item.id,
                "member": getattr(item.collected_by, "full_name", "N/A"),
                "amount": item.amount or Decimal("0.00"),
                "date": item.date_given,
                "evangelist_name": item.evangelist_name or "",
                "street_name": item.street_name or "",
            }
        )

    for item in specials:
        donor = getattr(item.member, "full_name", None) or item.donor_name or "N/A"
        rows.append(
            {
                "type": "special_contribution",
                "label": "Special Contribution",
                "id": item.id,
                "member": donor,
                "amount": item.amount or Decimal("0.00"),
                "date": item.date_given,
                "evangelist_name": item.evangelist_name or "",
                "street_name": item.street_name or "",
            }
        )

    rows.sort(key=lambda x: (x["date"], x["id"]), reverse=True)
    return rows


def _get_record_identity(record):
    user = getattr(record, "recorded_by_user", None)

    evangelist_name = _string_value(getattr(record, "evangelist_name", ""))
    street_name = _string_value(getattr(record, "street_name", ""))

    if not evangelist_name and user:
        if hasattr(user, "get_full_name"):
            evangelist_name = _string_value(user.get_full_name())
        if not evangelist_name:
            evangelist_name = _string_value(getattr(user, "username", ""))

    if not evangelist_name:
        evangelist_name = "Unknown Evangelist"

    if not street_name:
        street_name = "Street not set"

    return {
        "user_id": getattr(user, "id", None),
        "evangelist_name": evangelist_name,
        "street_name": street_name,
    }


def _build_finance_summary_rows(pledges, offerings, specials):
    grouped = {}

    def get_bucket(identity):
        key = (
            identity["user_id"],
            identity["evangelist_name"],
            identity["street_name"],
        )
        if key not in grouped:
            grouped[key] = {
                "user_id": identity["user_id"],
                "evangelist_name": identity["evangelist_name"],
                "street_name": identity["street_name"],
                "pledge_total": Decimal("0.00"),
                "construction_total": Decimal("0.00"),
                "offering_total": Decimal("0.00"),
                "special_total": Decimal("0.00"),
                "grand_total": Decimal("0.00"),
                "pledge_count": 0,
                "offering_count": 0,
                "special_count": 0,
                "records_count": 0,
            }
        return grouped[key]

    for item in pledges:
        identity = _get_record_identity(item)
        bucket = get_bucket(identity)
        bucket["pledge_total"] += item.pledge_amount or Decimal("0.00")
        bucket["construction_total"] += item.pledge_for_construction or Decimal("0.00")
        bucket["pledge_count"] += 1
        bucket["records_count"] += 1

    for item in offerings:
        identity = _get_record_identity(item)
        bucket = get_bucket(identity)
        bucket["offering_total"] += item.amount or Decimal("0.00")
        bucket["offering_count"] += 1
        bucket["records_count"] += 1

    for item in specials:
        identity = _get_record_identity(item)
        bucket = get_bucket(identity)
        bucket["special_total"] += item.amount or Decimal("0.00")
        bucket["special_count"] += 1
        bucket["records_count"] += 1

    rows = []
    for bucket in grouped.values():
        bucket["grand_total"] = (
            bucket["pledge_total"]
            + bucket["construction_total"]
            + bucket["offering_total"]
            + bucket["special_total"]
        )
        rows.append(bucket)

    rows.sort(
        key=lambda row: (
            row["grand_total"],
            row["evangelist_name"].lower(),
            row["street_name"].lower(),
        ),
        reverse=True,
    )
    return rows


def _filter_summary_target_records(queryset, user_id=None, evangelist_name="", street_name=""):
    if user_id:
        queryset = queryset.filter(recorded_by_user_id=user_id)
    elif evangelist_name:
        queryset = queryset.filter(evangelist_name__iexact=evangelist_name)

    if street_name and street_name.lower() != "street not set":
        queryset = queryset.filter(street_name__iexact=street_name)

    return queryset


@login_required(login_url="login")
def finance_dashboard(request):
    pledges, offerings, specials = _get_finance_base_querysets()
    pledges, offerings, specials, show_all = _apply_scope_to_finance_querysets(
        pledges,
        offerings,
        specials,
        request.user,
    )

    pledge_count = pledges.count()
    offering_count = offerings.count()
    special_count = specials.count()
    records_count = pledge_count + offering_count + special_count

    pledge_total = _sum_amount(pledges, "pledge_amount")
    pledge_construction_total = _sum_amount(pledges, "pledge_for_construction")
    pledge_combined_total = pledge_total + pledge_construction_total

    offering_total = _sum_amount(offerings, "amount")
    special_total = _sum_amount(specials, "amount")
    grand_total = pledge_combined_total + offering_total + special_total

    recent_rows = _combine_finance_rows(pledges, offerings, specials)[:6]

    tracking_payload = _build_evangelist_tracking_payload(request)
    current_street_name = "" if show_all else tracking_payload.get("street_name", "")

    summary_rows = _build_finance_summary_rows(pledges, offerings, specials) if show_all else []
    summary_count = len(summary_rows)
    summary_grand_total = sum(
        (row["grand_total"] for row in summary_rows),
        Decimal("0.00"),
    )
    summary_preview_rows = summary_rows[:5]

    context = {
        "pledge_total": pledge_total,
        "pledge_construction_total": pledge_construction_total,
        "pledge_combined_total": pledge_combined_total,
        "offering_total": offering_total,
        "special_total": special_total,
        "grand_total": grand_total,
        "pledge_count": pledge_count,
        "offering_count": offering_count,
        "special_count": special_count,
        "records_count": records_count,
        "recent_rows": recent_rows,
        "scope_mode": "all" if show_all else "mine",
        "scope_title": "All Finance Records" if show_all else "My Finance Records",
        "current_street_name": current_street_name,
        "can_view_summary": show_all,
        "summary_rows": summary_preview_rows,
        "summary_count": summary_count,
        "summary_grand_total": summary_grand_total,
    }
    return render(request, "evangelist/finance/dashboard.html", context)


@login_required(login_url="login")
def finance_street_summary(request):
    if not _can_view_all_finance(request.user):
        messages.error(request, "You do not have permission to view this summary.")
        return redirect("evangelist_finance_dashboard")

    pledges, offerings, specials = _get_finance_base_querysets()
    rows = _build_finance_summary_rows(pledges, offerings, specials)

    overall = {
        "pledge_total": sum((row["pledge_total"] for row in rows), Decimal("0.00")),
        "construction_total": sum((row["construction_total"] for row in rows), Decimal("0.00")),
        "offering_total": sum((row["offering_total"] for row in rows), Decimal("0.00")),
        "special_total": sum((row["special_total"] for row in rows), Decimal("0.00")),
        "grand_total": sum((row["grand_total"] for row in rows), Decimal("0.00")),
        "records_count": sum((row["records_count"] for row in rows), 0),
        "evangelist_count": len(rows),
    }

    context = {
        "rows": rows,
        "overall": overall,
    }
    return render(request, "evangelist/finance/street_summary.html", context)


@login_required(login_url="login")
def finance_street_detail(request):
    if not _can_view_all_finance(request.user):
        messages.error(request, "You do not have permission to view this breakdown.")
        return redirect("evangelist_finance_dashboard")

    raw_user_id = request.GET.get("user_id")
    evangelist_name = _string_value(request.GET.get("name"))
    street_name = _string_value(request.GET.get("street"))

    try:
        user_id = int(raw_user_id) if raw_user_id else None
    except (TypeError, ValueError):
        user_id = None

    if not user_id and not evangelist_name and not street_name:
        messages.error(request, "No evangelist or street was selected.")
        return redirect("evangelist_finance_street_summary")

    pledges, offerings, specials = _get_finance_base_querysets()

    pledges = _filter_summary_target_records(
        pledges,
        user_id=user_id,
        evangelist_name=evangelist_name,
        street_name=street_name,
    )
    offerings = _filter_summary_target_records(
        offerings,
        user_id=user_id,
        evangelist_name=evangelist_name,
        street_name=street_name,
    )
    specials = _filter_summary_target_records(
        specials,
        user_id=user_id,
        evangelist_name=evangelist_name,
        street_name=street_name,
    )

    rows = _combine_finance_rows(pledges, offerings, specials)

    pledge_total = _sum_amount(pledges, "pledge_amount")
    pledge_construction_total = _sum_amount(pledges, "pledge_for_construction")
    offering_total = _sum_amount(offerings, "amount")
    special_total = _sum_amount(specials, "amount")
    grand_total = pledge_total + pledge_construction_total + offering_total + special_total

    scope_bits = []
    if evangelist_name:
        scope_bits.append(evangelist_name)
    if street_name:
        scope_bits.append(street_name)

    scope_title = " / ".join(scope_bits) if scope_bits else "Evangelist Breakdown"

    context = {
        "scope_title": scope_title,
        "evangelist_name": evangelist_name,
        "street_name": street_name,
        "rows": rows,
        "pledge_total": pledge_total,
        "pledge_construction_total": pledge_construction_total,
        "offering_total": offering_total,
        "special_total": special_total,
        "grand_total": grand_total,
        "pledge_count": pledges.count(),
        "offering_count": offerings.count(),
        "special_count": specials.count(),
        "records_count": len(rows),
    }
    return render(
        request,
        "evangelist/finance/street_detail.html",
        context,
    )


@login_required(login_url="login")
def finance_list(request):
    pledges, offerings, specials = _get_finance_base_querysets()
    pledges, offerings, specials, show_all = _apply_scope_to_finance_querysets(
        pledges,
        offerings,
        specials,
        request.user,
    )

    rows = _combine_finance_rows(pledges, offerings, specials)

    pledge_total = _sum_amount(pledges, "pledge_amount")
    pledge_construction_total = _sum_amount(pledges, "pledge_for_construction")
    offering_total = _sum_amount(offerings, "amount")
    special_total = _sum_amount(specials, "amount")
    grand_total = pledge_total + pledge_construction_total + offering_total + special_total

    context = {
        "rows": rows,
        "records_count": len(rows),
        "pledge_total": pledge_total,
        "pledge_construction_total": pledge_construction_total,
        "offering_total": offering_total,
        "special_total": special_total,
        "grand_total": grand_total,
        "scope_mode": "all" if show_all else "mine",
        "scope_title": "All Finance Records" if show_all else "My Finance Records",
    }
    return render(request, "evangelist/finance/finance_list.html", context)


@login_required(login_url="login")
def finance_detail(request):
    record_type = request.GET.get("type")
    record_id = _safe_record_id(request)

    pledges, offerings, specials = _get_finance_base_querysets()
    pledges = _apply_scope_to_single_queryset(pledges, request.user)
    offerings = _apply_scope_to_single_queryset(offerings, request.user)
    specials = _apply_scope_to_single_queryset(specials, request.user)

    record = None
    label = "Finance Detail"

    if record_type == "pledge":
        if record_id:
            record = get_object_or_404(pledges, pk=record_id)
        else:
            record = _latest_or_none(pledges)
        label = "Pledge"

    elif record_type == "offering":
        if record_id:
            record = get_object_or_404(offerings, pk=record_id)
        else:
            record = _latest_or_none(offerings)
        label = "Offering"

    elif record_type == "special_contribution":
        if record_id:
            record = get_object_or_404(specials, pk=record_id)
        else:
            record = _latest_or_none(specials)
        label = "Special Contribution"

    else:
        latest_candidates = []

        pledge = _latest_or_none(pledges)
        offering = _latest_or_none(offerings)
        special = _latest_or_none(specials)

        if pledge:
            latest_candidates.append(("Pledge", pledge, pledge.date_given))
        if offering:
            latest_candidates.append(("Offering", offering, offering.date_given))
        if special:
            latest_candidates.append(
                ("Special Contribution", special, special.date_given)
            )

        if latest_candidates:
            latest_candidates.sort(key=lambda x: x[2], reverse=True)
            label, record, _ = latest_candidates[0]

    context = {
        "record": record,
        "record_type_label": label,
    }
    return render(request, "evangelist/finance/finance_detail.html", context)


@login_required(login_url="login")
def finance_reports(request):
    return render(request, "evangelist/finance/reports.html")

@login_required(login_url="login")
def daily_report(request):
    today = timezone.localdate()

    pledges = Pledge.objects.filter(date_given=today).select_related(
        "member", "year", "recorded_by_user"
    )
    offerings = Offerings.objects.filter(date_given=today).select_related(
        "collected_by",
        "recorded_by",
        "recorded_by_user",
        "offering_category",
        "outstation",
        "year",
    )
    specials = DonationItemFund.objects.filter(date_given=today).select_related(
        "member",
        "contribution_type",
        "year",
        "recorded_by_user",
    )

    pledges, offerings, specials, show_all = _apply_scope_to_finance_querysets(
        pledges,
        offerings,
        specials,
        request.user,
    )

    pledge_total = _sum_amount(pledges, "pledge_amount")
    pledge_construction_total = _sum_amount(pledges, "pledge_for_construction")
    pledge_combined_total = pledge_total + pledge_construction_total
    offering_total = _sum_amount(offerings, "amount")
    special_total = _sum_amount(specials, "amount")

    paid_qs = PledgePayment.objects.filter(
        pledge__in=pledges,
        payment_date=today,
    )
    total_paid = paid_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    total_remaining = pledge_combined_total - total_paid
    if total_remaining < Decimal("0.00"):
        total_remaining = Decimal("0.00")

    rows = _combine_finance_rows(pledges, offerings, specials)
    grand_total = pledge_combined_total + offering_total + special_total

    context = {
        "report_date": today,
        "report_label": "Daily Report",

        "pledge_total": pledge_total,
        "pledge_construction_total": pledge_construction_total,
        "pledge_combined_total": pledge_combined_total,
        "offering_total": offering_total,
        "special_total": special_total,
        "grand_total": grand_total,

        "total_paid": total_paid,
        "total_remaining": total_remaining,

        "rows": rows,
        "records_count": len(rows),
        "pledge_count": pledges.count(),
        "offering_count": offerings.count(),
        "special_count": specials.count(),

        "scope_mode": "all" if show_all else "mine",
    }
    return render(request, "evangelist/finance/reports/daily_report.html", context)


@login_required(login_url="login")
def monthly_report(request):
    today = timezone.localdate()

    pledges = Pledge.objects.filter(
        date_given__year=today.year,
        date_given__month=today.month,
    ).select_related("member", "year", "recorded_by_user")

    offerings = Offerings.objects.filter(
        date_given__year=today.year,
        date_given__month=today.month,
    ).select_related(
        "collected_by",
        "recorded_by",
        "recorded_by_user",
        "offering_category",
        "outstation",
        "year",
    )

    specials = DonationItemFund.objects.filter(
        date_given__year=today.year,
        date_given__month=today.month,
    ).select_related(
        "member",
        "contribution_type",
        "year",
        "recorded_by_user",
    )

    pledges, offerings, specials, show_all = _apply_scope_to_finance_querysets(
        pledges,
        offerings,
        specials,
        request.user,
    )

    pledge_total = _sum_amount(pledges, "pledge_amount")
    pledge_construction_total = _sum_amount(pledges, "pledge_for_construction")
    pledge_combined_total = pledge_total + pledge_construction_total
    offering_total = _sum_amount(offerings, "amount")
    special_total = _sum_amount(specials, "amount")

    paid_qs = PledgePayment.objects.filter(
        pledge__in=pledges,
        payment_date__year=today.year,
        payment_date__month=today.month,
    )
    total_paid = paid_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    total_remaining = pledge_combined_total - total_paid
    if total_remaining < Decimal("0.00"):
        total_remaining = Decimal("0.00")

    rows = _combine_finance_rows(pledges, offerings, specials)
    grand_total = pledge_combined_total + offering_total + special_total

    context = {
        "report_date": today,
        "report_label": "Monthly Report",
        "report_month_label": today.strftime("%B %Y"),

        "pledge_total": pledge_total,
        "pledge_construction_total": pledge_construction_total,
        "pledge_combined_total": pledge_combined_total,
        "offering_total": offering_total,
        "special_total": special_total,
        "grand_total": grand_total,

        "total_paid": total_paid,
        "total_remaining": total_remaining,

        "rows": rows,
        "records_count": len(rows),
        "pledge_count": pledges.count(),
        "offering_count": offerings.count(),
        "special_count": specials.count(),

        "scope_mode": "all" if show_all else "mine",
    }
    return render(request, "evangelist/finance/reports/monthly_report.html", context)


@login_required(login_url="login")
def yearly_report(request):
    today = timezone.localdate()

    pledges = Pledge.objects.filter(date_given__year=today.year).select_related(
        "member", "year", "recorded_by_user"
    )
    offerings = Offerings.objects.filter(date_given__year=today.year).select_related(
        "collected_by",
        "recorded_by",
        "recorded_by_user",
        "offering_category",
        "outstation",
        "year",
    )
    specials = DonationItemFund.objects.filter(
        date_given__year=today.year
    ).select_related(
        "member",
        "contribution_type",
        "year",
        "recorded_by_user",
    )

    pledges, offerings, specials, show_all = _apply_scope_to_finance_querysets(
        pledges,
        offerings,
        specials,
        request.user,
    )

    pledge_total = _sum_amount(pledges, "pledge_amount")
    pledge_construction_total = _sum_amount(pledges, "pledge_for_construction")
    pledge_combined_total = pledge_total + pledge_construction_total
    offering_total = _sum_amount(offerings, "amount")
    special_total = _sum_amount(specials, "amount")

    paid_qs = PledgePayment.objects.filter(
        pledge__in=pledges,
        payment_date__year=today.year,
    )
    total_paid = paid_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    total_remaining = pledge_combined_total - total_paid
    if total_remaining < Decimal("0.00"):
        total_remaining = Decimal("0.00")

    rows = _combine_finance_rows(pledges, offerings, specials)
    grand_total = pledge_combined_total + offering_total + special_total

    context = {
        "report_date": today,
        "report_label": "Yearly Report",
        "report_year": today.year,

        "pledge_total": pledge_total,
        "pledge_construction_total": pledge_construction_total,
        "pledge_combined_total": pledge_combined_total,
        "offering_total": offering_total,
        "special_total": special_total,
        "grand_total": grand_total,

        "total_paid": total_paid,
        "total_remaining": total_remaining,

        "rows": rows,
        "records_count": len(rows),
        "pledge_count": pledges.count(),
        "offering_count": offerings.count(),
        "special_count": specials.count(),

        "scope_mode": "all" if show_all else "mine",
    }
    return render(request, "evangelist/finance/reports/yearly_report.html", context)


def _apply_pledge_scope_to_queryset(queryset, user):
    """
    Scope maalum ya pledges:
    - Superuser / finance-wide users -> waone zote
    - Evangelist -> aone pledges zote za members wa mtaa wake,
      hata kama zimetengenezwa na member mwenyewe
    - Wengine -> waone records zao tu
    """
    if _can_view_all_finance(user):
        return queryset

    role = (getattr(user, "user_type", "") or "").strip().upper().replace(" ", "_")

    if role == "EVANGELIST":
        church_member = _get_user_church_member(user)
        street = (getattr(church_member, "address", "") or "").strip()

        if street:
            return queryset.filter(member__address__iexact=street)

        return queryset.none()

    return queryset.filter(recorded_by_user=user)


@login_required(login_url="login")
def finance_detail(request):
    record_type = request.GET.get("type")
    record_id = _safe_record_id(request)

    pledges, offerings, specials = _get_finance_base_querysets()
    pledges = _apply_pledge_scope_to_queryset(pledges, request.user)
    offerings = _apply_scope_to_single_queryset(offerings, request.user)
    specials = _apply_scope_to_single_queryset(specials, request.user)

    record = None
    label = "Finance Detail"

    if record_type == "pledge":
        if record_id:
            record = get_object_or_404(pledges, pk=record_id)
        else:
            record = _latest_or_none(pledges)
        label = "Pledge"

    elif record_type == "offering":
        if record_id:
            record = get_object_or_404(offerings, pk=record_id)
        else:
            record = _latest_or_none(offerings)
        label = "Offering"

    elif record_type == "special_contribution":
        if record_id:
            record = get_object_or_404(specials, pk=record_id)
        else:
            record = _latest_or_none(specials)
        label = "Special Contribution"

    else:
        latest_candidates = []

        pledge = _latest_or_none(pledges)
        offering = _latest_or_none(offerings)
        special = _latest_or_none(specials)

        if pledge:
            latest_candidates.append(("Pledge", pledge, pledge.date_given))
        if offering:
            latest_candidates.append(("Offering", offering, offering.date_given))
        if special:
            latest_candidates.append(
                ("Special Contribution", special, special.date_given)
            )

        if latest_candidates:
            latest_candidates.sort(key=lambda x: x[2], reverse=True)
            label, record, _ = latest_candidates[0]

    context = {
        "record": record,
        "record_type_label": label,
    }
    return render(request, "evangelist/finance/finance_detail.html", context)


@login_required(login_url="login")
def pledge_list(request):
    pledges = Pledge.objects.select_related(
        "member",
        "year",
        "recorded_by_user",
    ).order_by("-date_given", "-id")

    pledges = _apply_pledge_scope_to_queryset(pledges, request.user)
    base_pledges = pledges

    search = (request.GET.get("search") or "").strip()
    member_id = (request.GET.get("member") or "").strip()
    year_id = (request.GET.get("year") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    if search:
        pledges = pledges.filter(member__full_name__icontains=search)

    if member_id:
        pledges = pledges.filter(member_id=member_id)

    if year_id:
        try:
            pledges = pledges.filter(year_id=year_id)
        except Exception:
            try:
                pledges = pledges.filter(year__year=year_id)
            except Exception:
                pass

    if from_date:
        try:
            pledges = pledges.filter(date_given__gte=from_date)
        except Exception:
            pass

    if to_date:
        try:
            pledges = pledges.filter(date_given__lte=to_date)
        except Exception:
            pass

    pledge_list = list(pledges)

    payment_rows = PledgePayment.objects.filter(pledge__in=pledge_list).only(
        "pledge_id",
        "amount",
    )

    payment_map = {}
    for payment in payment_rows:
        pledge_id = payment.pledge_id
        if pledge_id not in payment_map:
            payment_map[pledge_id] = {
                "total_paid": Decimal("0.00"),
                "payment_count": 0,
            }

        payment_map[pledge_id]["total_paid"] += payment.amount or Decimal("0.00")
        payment_map[pledge_id]["payment_count"] += 1

    for pledge in pledge_list:
        total_paid = payment_map.get(pledge.id, {}).get("total_paid", Decimal("0.00"))
        payment_count = payment_map.get(pledge.id, {}).get("payment_count", 0)

        total_pledge_amount = (
            (pledge.pledge_amount or Decimal("0.00"))
            + (pledge.pledge_for_construction or Decimal("0.00"))
        )

        remaining_balance = total_pledge_amount - total_paid
        if remaining_balance < 0:
            remaining_balance = Decimal("0.00")

        pledge.total_paid = total_paid
        pledge.payment_count = payment_count
        pledge.total_pledge_amount = total_pledge_amount
        pledge.remaining_balance = remaining_balance

    context = {
        "pledges": pledge_list,
        "records_count": len(pledge_list),
        "total_amount": sum(
            ((pledge.pledge_amount or Decimal("0.00")) for pledge in pledge_list),
            Decimal("0.00"),
        ),
        "latest_record": pledge_list[0] if pledge_list else None,
        "construction_total": sum(
            ((pledge.pledge_for_construction or Decimal("0.00")) for pledge in pledge_list),
            Decimal("0.00"),
        ),
        "total_paid": sum(
            ((pledge.total_paid or Decimal("0.00")) for pledge in pledge_list),
            Decimal("0.00"),
        ),
        "total_remaining": sum(
            ((pledge.remaining_balance or Decimal("0.00")) for pledge in pledge_list),
            Decimal("0.00"),
        ),
        "search": search,
        "selected_member": member_id,
        "selected_year": year_id,
        "from_date": from_date,
        "to_date": to_date,
        "filter_pledges": base_pledges,
    }
    return render(request, "evangelist/finance/pledges/pledge_list.html", context)


@login_required(login_url="login")
def pledge_form(request):
    current_year = _get_current_year()
    record_id = _safe_record_id(request)

    pledges = Pledge.objects.select_related(
        "member",
        "year",
        "recorded_by_user",
    ).order_by("-date_given", "-id")
    pledges = _apply_pledge_scope_to_queryset(pledges, request.user)

    pledge_instance = None
    if record_id:
        pledge_instance = get_object_or_404(pledges, pk=record_id)

    if request.method == "POST":
        form = EvangelistPledgeForm(
            request.POST,
            instance=pledge_instance,
            user=request.user,
        )

        if not current_year and not pledge_instance:
            messages.error(request, "No current year has been set in settings.")
        elif form.is_valid():
            pledge = form.save(commit=False)

            if current_year:
                pledge.year = current_year
            elif not pledge.year and pledge_instance:
                pledge.year = pledge_instance.year

            _apply_evangelist_tracking(pledge, request)
            pledge.save()

            if pledge_instance:
                messages.success(request, "Pledge updated successfully.")
            else:
                messages.success(request, "Pledge saved successfully.")

            return redirect(f"{reverse('evangelist_pledge_detail')}?id={pledge.id}")
    else:
        form = EvangelistPledgeForm(
            instance=pledge_instance,
            user=request.user,
        )

    context = {
        "form": form,
        "current_year": current_year,
        "pledge": pledge_instance,
        "is_edit": pledge_instance is not None,
    }
    return render(request, "evangelist/finance/pledges/pledge_form.html", context)


@login_required(login_url="login")
def pledge_detail(request):
    record_id = _safe_record_id(request)

    pledges = Pledge.objects.select_related(
        "member",
        "year",
        "recorded_by_user",
    )
    pledges = _apply_pledge_scope_to_queryset(pledges, request.user)

    if record_id:
        pledge = get_object_or_404(pledges, pk=record_id)
    else:
        pledge = _latest_or_none(pledges)

    payments = []
    total_paid = Decimal("0.00")
    total_pledge_amount = Decimal("0.00")
    remaining_balance = Decimal("0.00")
    payment_add_url = None
    pledge_edit_url = None

    if pledge:
        payments = list(
            PledgePayment.objects.filter(pledge=pledge).order_by("-payment_date", "-id")
        )

        total_paid = sum(
            ((payment.amount or Decimal("0.00")) for payment in payments),
            Decimal("0.00"),
        )

        total_pledge_amount = (
            (pledge.pledge_amount or Decimal("0.00"))
            + (pledge.pledge_for_construction or Decimal("0.00"))
        )

        remaining_balance = total_pledge_amount - total_paid
        if remaining_balance < 0:
            remaining_balance = Decimal("0.00")

        pledge.total_paid = total_paid
        pledge.total_pledge_amount = total_pledge_amount
        pledge.remaining_balance = remaining_balance

        try:
            payment_add_url = f"{reverse('evangelist_pledge_payment_add')}?id={pledge.id}"
        except NoReverseMatch:
            payment_add_url = None

        try:
            pledge_edit_url = f"{reverse('evangelist_pledge_add')}?id={pledge.id}"
        except NoReverseMatch:
            pledge_edit_url = None

    context = {
        "pledge": pledge,
        "record": pledge,
        "payments": payments,
        "total_paid": total_paid,
        "total_pledge_amount": total_pledge_amount,
        "remaining_balance": remaining_balance,
        "payment_add_url": payment_add_url,
        "pledge_edit_url": pledge_edit_url,
    }
    return render(request, "evangelist/finance/pledges/pledge_detail.html", context)


@login_required(login_url="login")
def pledge_payment_add(request):
    record_id = _safe_record_id(request)

    if not record_id:
        messages.error(request, "No pledge was selected.")
        return redirect("evangelist_pledge_list")

    pledges = Pledge.objects.select_related(
        "member",
        "year",
        "recorded_by_user",
    )
    pledges = _apply_pledge_scope_to_queryset(pledges, request.user)

    pledge = get_object_or_404(pledges, pk=record_id)

    payments = pledge.pledge_payments.all().order_by("-payment_date", "-id")

    total_paid = sum(
        ((payment.amount or Decimal("0.00")) for payment in payments),
        Decimal("0.00"),
    )

    total_pledge_amount = (
        (pledge.pledge_amount or Decimal("0.00"))
        + (pledge.pledge_for_construction or Decimal("0.00"))
    )

    remaining_balance = total_pledge_amount - total_paid
    if remaining_balance < 0:
        remaining_balance = Decimal("0.00")

    if request.method == "POST":
        form = PledgePaymentForm(request.POST, pledge=pledge)

        if form.is_valid():
            payment = form.save(commit=False)
            payment.pledge = pledge
            payment.recorded_by_user = request.user
            payment.save()

            messages.success(request, "Pledge payment recorded successfully.")
            return redirect(f"{reverse('evangelist_pledge_detail')}?id={pledge.id}")
    else:
        form = PledgePaymentForm(pledge=pledge)

    context = {
        "pledge": pledge,
        "form": form,
        "payments": payments,
        "total_paid": total_paid,
        "total_pledge_amount": total_pledge_amount,
        "remaining_balance": remaining_balance,
    }
    return render(
        request,
        "evangelist/finance/pledges/pledge_payment_form.html",
        context,
    )

@login_required(login_url="login")
def special_contribution_list(request):
    contributions = DonationItemFund.objects.select_related(
        "member",
        "contribution_type",
        "year",
        "recorded_by_user",
    ).order_by("-date_given", "-id")

    contributions = _apply_scope_to_single_queryset(contributions, request.user)
    base_contributions = contributions

    search = (request.GET.get("search") or "").strip()
    contribution_type_id = (request.GET.get("contribution_type") or "").strip()
    member_id = (request.GET.get("member") or "").strip()
    period = (request.GET.get("period") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    if search:
        contributions = contributions.filter(
            Q(donor_name__icontains=search)
            | Q(member__full_name__icontains=search)
            | Q(contribution_type__name__icontains=search)
            | Q(period__icontains=search)
        )

    if contribution_type_id:
        contributions = contributions.filter(contribution_type_id=contribution_type_id)

    if member_id:
        contributions = contributions.filter(member_id=member_id)

    if period:
        contributions = contributions.filter(period__icontains=period)

    if from_date:
        try:
            contributions = contributions.filter(date_given__gte=from_date)
        except Exception:
            pass

    if to_date:
        try:
            contributions = contributions.filter(date_given__lte=to_date)
        except Exception:
            pass

    context = {
        "special_contributions": contributions,
        "records_count": contributions.count(),
        "total_amount": _sum_amount(contributions, "amount"),
        "latest_record": contributions.first(),

        # filters state
        "search": search,
        "selected_contribution_type": contribution_type_id,
        "selected_member": member_id,
        "selected_period": period,
        "from_date": from_date,
        "to_date": to_date,

        # filter sources
        "filter_contributions": base_contributions,
    }
    return render(
        request,
        "evangelist/finance/special_contributions/special_contribution_list.html",
        context,
    )


@login_required(login_url="login")
def special_contribution_form(request):
    current_year = _get_current_year()
    record_id = _safe_record_id(request)

    contributions = DonationItemFund.objects.select_related(
        "member",
        "year",
        "contribution_type",
    ).order_by("-date_given", "-id")
    contributions = _apply_scope_to_single_queryset(contributions, request.user)

    contribution_instance = None
    if record_id:
        contribution_instance = get_object_or_404(contributions, pk=record_id)

    if request.method == "POST":
        form = EvangelistSpecialContributionForm(
            request.POST,
            instance=contribution_instance,
            user=request.user,
        )

        if not current_year and not contribution_instance:
            messages.error(request, "No current year has been set in settings.")
        elif form.is_valid():
            contribution = form.save(commit=False)

            if current_year:
                contribution.year = current_year
            elif not contribution.year and contribution_instance:
                contribution.year = contribution_instance.year

            contribution.date_given = contribution.date_given or timezone.localdate()

            if not contribution.period:
                contribution.period = contribution.date_given.strftime("%B %Y")

            _apply_evangelist_tracking(contribution, request)

            contribution.save()

            if contribution_instance:
                messages.success(request, "Special contribution updated successfully.")
            else:
                messages.success(request, "Special contribution saved successfully.")

            return redirect(
                f"{reverse('evangelist_special_contribution_detail')}?id={contribution.id}"
            )
    else:
        form = EvangelistSpecialContributionForm(
            instance=contribution_instance,
            user=request.user,
        )

    context = {
        "form": form,
        "current_year": current_year,
        "special_contribution": contribution_instance,
        "is_edit": contribution_instance is not None,
    }
    return render(
        request,
        "evangelist/finance/special_contributions/special_contribution_form.html",
        context,
    )

@login_required(login_url="login")
def special_contribution_detail(request):
    record_id = _safe_record_id(request)

    contributions = DonationItemFund.objects.select_related(
        "member",
        "contribution_type",
        "year",
        "recorded_by_user",
    )
    contributions = _apply_scope_to_single_queryset(contributions, request.user)

    if record_id:
        contribution = get_object_or_404(contributions, pk=record_id)
    else:
        contribution = _latest_or_none(contributions)

    context = {
        "special_contribution": contribution,
        "record": contribution,
    }
    return render(
        request,
        "evangelist/finance/special_contributions/special_contribution_detail.html",
        context,
    )


@login_required(login_url="login")
def offering_list(request):
    offerings = Offerings.objects.select_related(
        "collected_by",
        "recorded_by",
        "recorded_by_user",
        "offering_category",
        "outstation",
        "year",
    ).order_by("-date_given", "-id")

    offerings = _apply_scope_to_single_queryset(offerings, request.user)
    base_offerings = offerings

    search = (request.GET.get("search") or "").strip()
    category_id = (request.GET.get("category") or "").strip()
    collected_by_id = (request.GET.get("collected_by") or "").strip()
    outstation_id = (request.GET.get("outstation") or "").strip()
    service_time = (request.GET.get("service_time") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    if search:
        offerings = offerings.filter(mass_name__icontains=search)

    if category_id:
        offerings = offerings.filter(offering_category_id=category_id)

    if collected_by_id:
        offerings = offerings.filter(collected_by_id=collected_by_id)

    if outstation_id:
        offerings = offerings.filter(outstation_id=outstation_id)

    if service_time:
        offerings = offerings.filter(service_time=service_time)

    if from_date:
        try:
            offerings = offerings.filter(date_given__gte=from_date)
        except Exception:
            pass

    if to_date:
        try:
            offerings = offerings.filter(date_given__lte=to_date)
        except Exception:
            pass

    context = {
        "offerings": offerings,
        "records_count": offerings.count(),
        "total_amount": _sum_amount(offerings, "amount"),
        "latest_record": offerings.first(),

        # filters state
        "search": search,
        "selected_category": category_id,
        "selected_collected_by": collected_by_id,
        "selected_outstation": outstation_id,
        "selected_service_time": service_time,
        "from_date": from_date,
        "to_date": to_date,

        # filter sources
        "filter_offerings": base_offerings,
        "service_time_choices": Offerings.SERVICE_TIME_CHOICES,
    }
    return render(request, "evangelist/finance/offerings/offering_list.html", context)

@login_required(login_url="login")
def offering_form(request):
    current_year = _get_current_year()
    user_church_member = _get_user_church_member(request.user)
    record_id = _safe_record_id(request)

    offerings = Offerings.objects.select_related(
        "collected_by",
        "recorded_by",
        "year",
        "offering_category",
        "outstation",
    ).order_by("-date_given", "-id")
    offerings = _apply_scope_to_single_queryset(offerings, request.user)

    offering_instance = None
    if record_id:
        offering_instance = get_object_or_404(offerings, pk=record_id)

    if request.method == "POST":
        form = EvangelistOfferingForm(
            request.POST,
            instance=offering_instance,
            user=request.user,
        )

        if not current_year and not offering_instance:
            messages.error(request, "No current year has been set in settings.")
        elif form.is_valid():
            offering = form.save(commit=False)

            if current_year:
                offering.year = current_year
            elif not offering.year and offering_instance:
                offering.year = offering_instance.year

            offering.date_given = offering.date_given or timezone.localdate()

            if user_church_member:
                offering.recorded_by = user_church_member

                if hasattr(offering, "outstation") and not offering.outstation:
                    user_outstation = getattr(user_church_member, "outstation", None)
                    if user_outstation:
                        offering.outstation = user_outstation

            _apply_evangelist_tracking(offering, request)

            offering.save()

            if offering_instance:
                messages.success(request, "Offering updated successfully.")
            else:
                messages.success(request, "Offering saved successfully.")

            return redirect(f"{reverse('evangelist_offering_detail')}?id={offering.id}")
    else:
        form = EvangelistOfferingForm(
            instance=offering_instance,
            user=request.user,
        )

    context = {
        "form": form,
        "current_year": current_year,
        "offering": offering_instance,
        "is_edit": offering_instance is not None,
    }
    return render(request, "evangelist/finance/offerings/offering_form.html", context)
@login_required(login_url="login")
def offering_detail(request):
    record_id = _safe_record_id(request)

    offerings = Offerings.objects.select_related(
        "collected_by",
        "recorded_by",
        "recorded_by_user",
        "offering_category",
        "outstation",
        "year",
    )
    offerings = _apply_scope_to_single_queryset(offerings, request.user)

    if record_id:
        offering = get_object_or_404(offerings, pk=record_id)
    else:
        offering = _latest_or_none(offerings)

    context = {
        "offering": offering,
        "record": offering,
    }
    return render(request, "evangelist/finance/offerings/offering_detail.html", context)
