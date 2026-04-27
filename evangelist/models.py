from django.conf import settings
from django.db import models
from django.utils import timezone

from finance.models import Pledge
from leaders.models import Leader


class EvangelistReport(models.Model):
    """
    Head-count and cash-breakdown for a single worship service.
    """

    # Attendance
    children_count = models.PositiveIntegerField(
        help_text="Number of children present."
    )
    adults_count = models.PositiveIntegerField(
        help_text="Number of adults present."
    )

    # Cash breakdown (TZS)
    count_10000 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 10,000 TZS notes.",
    )
    count_5000 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 5,000 TZS notes.",
    )
    count_2000 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 2,000 TZS notes.",
    )
    count_1000 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 1,000 TZS notes.",
    )
    count_500 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 500 TZS coins.",
    )
    count_200 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 200 TZS coins.",
    )
    count_100 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 100 TZS coins.",
    )
    count_50 = models.PositiveIntegerField(
        default=0,
        help_text="Number of 50 TZS coins.",
    )

    # Date field
    date_given = models.DateField(
        default=timezone.now,
        help_text="Date the offering was given (defaults to today).",
    )

    # Timestamps
    date_created = models.DateTimeField(auto_now_add=True)
    date_updated = models.DateTimeField(auto_now=True)

    @property
    def total_cash(self) -> int:
        """
        Returns the total cash amount in Tanzanian shillings.
        """
        return (
            self.count_10000 * 10000
            + self.count_5000 * 5000
            + self.count_2000 * 2000
            + self.count_1000 * 1000
            + self.count_500 * 500
            + self.count_200 * 200
            + self.count_100 * 100
            + self.count_50 * 50
        )

    @property
    def total_attendance(self) -> int:
        return self.children_count + self.adults_count

    def __str__(self):
        return (
            f"{self.date_given} - {self.total_attendance} attendees - "
            f"TZS {self.total_cash:,}"
        )

    class Meta:
        ordering = ["-date_given"]
        verbose_name = "Evangelist Report"
        verbose_name_plural = "Evangelist Reports"


class ElderDuty(models.Model):
    """
    Associates one or more elders with a specific EvangelistReport.
    Only leaders whose occupation is 'Elder' appear in the dropdown.
    """

    evangelist_report = models.ForeignKey(
        EvangelistReport,
        on_delete=models.CASCADE,
        related_name="elder_duties",
        help_text="The evangelist report this duty record belongs to.",
    )

    elder = models.ForeignKey(
        Leader,
        on_delete=models.PROTECT,
        limit_choices_to={"occupation": "Elder"},
        related_name="elder_duties",
        help_text="Select an elder who was on duty.",
    )

    date_created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.elder} - {self.evangelist_report.date_given}"

    class Meta:
        unique_together = ("evangelist_report", "elder")
        verbose_name = "Elder on Duty"
        verbose_name_plural = "Elders on Duty"


class PledgePayment(models.Model):
    """
    Records partial payments made against a pledge so the balance
    can be reduced gradually over time.
    """

    pledge = models.ForeignKey(
        Pledge,
        on_delete=models.CASCADE,
        related_name="pledge_payments",
        help_text="The pledge this payment belongs to.",
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Amount paid toward the pledge.",
    )
    payment_date = models.DateField(
        default=timezone.localdate,
        help_text="Date the payment was made.",
    )
    note = models.TextField(
        blank=True,
        null=True,
        help_text="Optional note for this payment.",
    )
    recorded_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="evangelist_pledge_payments",
        help_text="User who recorded this pledge payment.",
    )
    date_created = models.DateTimeField(auto_now_add=True)
    date_updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        member_name = getattr(self.pledge.member, "full_name", str(self.pledge.member))
        return f"{member_name} - TZS {self.amount} on {self.payment_date}"

    class Meta:
        ordering = ["-payment_date", "-id"]
        verbose_name = "Pledge Payment"
        verbose_name_plural = "Pledge Payments"
