from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.timezone import localtime, now

from church_management_system.accounts.decorators import admin_required, church_member_required
from finance.forms import MemberPledgeForm
from finance.models import Pledge, Tithe
from news.forms import NewsForm
from news.models import News, NewsMedia
from notifications.models import Notification
from settings.models import Year


def _normalized_role(user):
    return (getattr(user, "user_type", "") or "").strip().upper().replace(" ", "_")


def is_church_member(user):
    return user.is_authenticated and _normalized_role(user) in {"CHURCH_MEMBER", "MEMBER"}


def _get_logged_in_church_member(request):
    return getattr(request.user, "church_member", None)


def _calculate_age(dob):
    if not dob:
        return "----"
    today = date.today()
    years = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    return f"{years} years old"


def _since_created(created):
    if not created:
        return "N/A"
    delta = now() - created
    if delta.days < 1:
        if delta.seconds < 60:
            return "Just now"
        if delta.seconds < 3600:
            return f"{delta.seconds // 60} minute(s) ago"
        return f"{delta.seconds // 3600} hour(s) ago"
    if delta.days == 1:
        return "1 day ago"
    if delta.days < 7:
        return f"{delta.days} day(s) ago"
    if delta.days < 30:
        return f"{delta.days // 7} week(s) ago"
    if delta.days < 365:
        return f"{delta.days // 30} month(s) ago"
    return f"{delta.days // 365} year(s) ago"


def calculate_time_since(created_at):
    if not created_at:
        return "N/A"

    delta = now() - created_at
    if delta < timedelta(minutes=1):
        return "Just now"
    elif delta < timedelta(hours=1):
        minutes = delta.seconds // 60
        return f"{minutes} minute{'s' if minutes > 1 else ''} ago"
    elif delta < timedelta(days=1):
        hours = delta.seconds // 3600
        return f"{hours} hour{'s' if hours > 1 else ''} ago"
    elif delta < timedelta(weeks=1):
        days = delta.days
        return f"{days} day{'s' if days > 1 else ''} ago"
    elif delta < timedelta(days=30):
        weeks = delta.days // 7
        return f"{weeks} week{'s' if weeks > 1 else ''} ago"
    elif delta < timedelta(days=365):
        months = delta.days // 30
        return f"{months} month{'s' if months > 1 else ''} ago"
    else:
        years = delta.days // 365
        return f"{years} year{'s' if years > 1 else ''} ago"


@login_required(login_url="login")
def logged_member_details(request):
    church_member = _get_logged_in_church_member(request)
    if not church_member:
        messages.error(
            request,
            "Your account is not linked to a church member record. Please contact the parish office for assistance.",
        )
        return redirect("member_dashboard")

    since_created = _since_created(church_member.date_created)
    age_text = _calculate_age(church_member.date_of_birth)

    def yes_no(v: bool) -> str:
        return "✅" if bool(v) else "❌"

    def yes_no_tri(v) -> str:
        if v is True:
            return "✅ Yes"
        if v is False:
            return "❌ No"
        return "----"

    if church_member.cell:
        cell_display = f"{church_member.cell.name} ({church_member.cell.outstation.name})"
    else:
        cell_display = "----"

    details = {
        "👤 Full Name": church_member.full_name,
        "🆔 Member ID": church_member.member_id or "----",
        "🎂 Date of Birth": (
            church_member.date_of_birth.strftime("%d %B, %Y")
            if church_member.date_of_birth
            else "----"
        ),
        "🔢 Age": age_text,
        "⚥ Gender": church_member.gender or "----",
        "📞 Phone Number": church_member.phone_number or "----",
        "📧 Email": church_member.email or "----",
        "🏠 Address (Street)": church_member.address or "----",
        "🏘️ Cell & Outstation": cell_display,
        "🔘 Status": {
            "Active": "✅ Active",
            "Pending": "⏳ Pending",
            "Inactive": "❌ Inactive",
        }.get(church_member.status, "❓ Unknown"),
        "📅 Date Created": (
            f"{localtime(church_member.date_created).strftime('%d %B, %Y %I:%M %p')} ({since_created})"
            if church_member.date_created
            else "----"
        ),
        "🌊 Baptized": yes_no(church_member.is_baptised),
        "🗓️ Date of Baptism": (
            church_member.date_of_baptism.strftime("%d %B, %Y")
            if church_member.date_of_baptism
            else "----"
        ),
        "🕊️ Confirmed": yes_no(church_member.is_confirmed),
        "🗓️ Date of Confirmation": (
            church_member.date_confirmed.strftime("%d %B, %Y")
            if church_member.date_confirmed
            else "----"
        ),
        "🍞 Receives Holy Communion": yes_no_tri(church_member.receives_holy_communion),
        "💍 Marital Status": church_member.marital_status or "----",
        "🗓️ Date of Marriage": (
            church_member.date_of_marriage.strftime("%d %B, %Y")
            if church_member.date_of_marriage
            else "----"
        ),
        "📛 Emergency Contact Name": church_member.emergency_contact_name or "----",
        "📞 Emergency Contact Phone": church_member.emergency_contact_phone or "----",
    }

    documents = {
        "📜 Baptism Certificate": (
            church_member.baptism_certificate.url if church_member.baptism_certificate else None
        ),
        "🕊️ Confirmation Certificate": (
            church_member.confirmation_certificate.url if church_member.confirmation_certificate else None
        ),
        "📸 Passport": church_member.passport.url if church_member.passport else None,
    }

    return render(
        request,
        "churchmember/logged_member_details.html",
        {
            "church_member": church_member,
            "details": details,
            "documents": documents,
        },
    )


def is_member_news_admin(user):
    return user.is_authenticated and (
        user.is_superuser or _normalized_role(user) == "ADMIN"
    )


def is_member_news_viewer(user):
    return user.is_authenticated and _normalized_role(user) in {"CHURCH_MEMBER", "MEMBER"}


@login_required(login_url="login")
@user_passes_test(is_member_news_admin, login_url="login")
def member_create_news_view(request, pk=None):
    news = get_object_or_404(News, pk=pk) if pk else None

    if request.method == "POST":
        form = NewsForm(request.POST, instance=news)
        media_types = request.POST.getlist("media_type")
        media_files = request.FILES.getlist("file")

        if form.is_valid():
            saved_news = form.save()

            if pk:
                saved_news.media.all().delete()

            for media_type, media_file in zip(media_types, media_files):
                if media_type and media_file:
                    NewsMedia.objects.create(
                        news=saved_news,
                        media_type=media_type,
                        file=media_file,
                    )

            messages.success(
                request,
                "✅ News post updated successfully!" if pk else "✅ News post created successfully!",
            )
            return redirect("member_news_list")
        else:
            messages.error(request, "❌ Please correct the errors in the form.")
    else:
        form = NewsForm(instance=news)

    return render(
        request,
        "churchmember/member_create_news.html",
        {"form": form, "news": news},
    )


@login_required(login_url="login")
@user_passes_test(is_member_news_viewer, login_url="login")
def member_news_list_view(request):
    news_list = News.objects.all().order_by("-created_at")

    for news in news_list:
        news.time_since_created = calculate_time_since(news.created_at)

    return render(
        request,
        "churchmember/member_news_list.html",
        {"news_list": news_list},
    )


@login_required(login_url="login")
@user_passes_test(is_member_news_viewer, login_url="login")
def member_news_detail_view(request, pk):
    news = get_object_or_404(News, pk=pk)
    news.time_since_created = calculate_time_since(news.created_at)

    images = news.media.filter(media_type="image")
    videos = news.media.filter(media_type="video")
    documents = news.media.filter(media_type="document")

    return render(
        request,
        "churchmember/member_news_detail.html",
        {
            "news": news,
            "images": images,
            "videos": videos,
            "documents": documents,
        },
    )


@login_required(login_url="login")
@user_passes_test(is_member_news_admin, login_url="login")
def member_delete_news_view(request, pk):
    news = get_object_or_404(News, pk=pk)

    if request.method == "POST":
        news.media.all().delete()
        news.delete()
        messages.success(
            request,
            "🗑️ News post and all associated media deleted successfully!",
        )
        return redirect("member_news_list")

    return render(
        request,
        "churchmember/member_delete_news.html",
        {"news": news},
    )


@login_required(login_url="login")
@user_passes_test(is_church_member, login_url="login")
def member_notifications_view(request):
    church_member = _get_logged_in_church_member(request)
    if not church_member:
        messages.error(
            request,
            "Your account is not linked to a church member record. Please contact the parish office for assistance.",
        )
        return redirect("member_dashboard")

    notifications = Notification.objects.filter(
        church_member=church_member
    ).order_by("-created_at")
    notifications.filter(is_read=False).update(is_read=True)

    return render(
        request,
        "churchmember/member_notifications.html",
        {"notifications": notifications},
    )


@login_required(login_url="login")
@user_passes_test(is_church_member, login_url="login")
def member_tithes_view(request):
    church_member = _get_logged_in_church_member(request)
    if not church_member:
        messages.error(
            request,
            "Your account is not linked to a church member record. Please contact the parish office for assistance.",
        )
        return redirect("member_dashboard")

    tithes = Tithe.objects.filter(member=church_member).order_by("-date_given")

    return render(
        request,
        "churchmember/member_tithes.html",
        {"tithes": tithes},
    )


@login_required
@church_member_required
def member_pledge_create_view(request):
    church_member = _get_logged_in_church_member(request)

    if not church_member:
        messages.error(
            request,
            "Your account is not linked to a church member record. Please contact the church office."
        )
        return redirect("member_dashboard")

    if request.method == "POST":
        form = MemberPledgeForm(request.POST, member=church_member)
        if form.is_valid():
            form.save()
            messages.success(request, "Pledge successfully recorded!")
            return redirect("member_pledge_list")
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = MemberPledgeForm(member=church_member)

    context = {
        "form": form,
        "church_member": church_member,
    }
    return render(request, "churchmember/member_pledge_form.html", context)


@login_required
@church_member_required
def member_pledge_list_view(request):
    church_member = _get_logged_in_church_member(request)

    if not church_member:
        messages.error(
            request,
            "Your account is not linked to a church member record. Please contact the church office."
        )
        return redirect("member_dashboard")

    pledges = (
        Pledge.objects.filter(member=church_member)
        .select_related("member", "year")
        .order_by("-date_given", "-date_created")
    )

    all_years = Year.objects.all().order_by("year")
    months_list = [label for value, label in Pledge.MONTH_CHOICES]

    current_year_obj = Year.objects.filter(is_current=True).first()
    current_year_val = str(current_year_obj.year) if current_year_obj else ""

    context = {
        "church_member": church_member,
        "pledges": pledges,
        "all_years": all_years,
        "months_list": months_list,
        "current_year_val": current_year_val,
    }
    return render(request, "churchmember/member_pledge_list.html", context)


@login_required
@church_member_required
def chatbot_view(request):
    user = request.user

    faq = {
        "How can I see my details?": "You can see your details from the details section on your dashboard, sidebar, or quick actions.",
        "How can I see the posts?": "You can view church posts/news from the Posts section on your dashboard, sidebar, or quick actions.",
        "Can I create posts?": "No. Your account is allowed to view church posts/news only.",
        "How can I see the notifications?": "You can see your notifications from the notifications section on your dashboard, sidebar, or quick actions.",
        "How can I see my tithe history?": "You can see your tithe history from the tithe history section.",
        "How can I see my pledges?": "You can see your pledges from the pledge list section and create a new one from the pledge create page if that option is available on your dashboard.",
        "How can I get more support?": "You can get more support by contacting the church directly via email at <a href='mailto:kigangomkwawa123@gmail.com'>kigangomkwawa123@gmail.com</a> or by calling <a href='tel:+255767972343'>+255767972343</a>.",
        "Where can I get services like this?": "You can get services like this by contacting Kizitasoft Company Limited at <a href='tel:+255762023662'>+255762023662</a>, <a href='tel:+255741943155'>+255741943155</a>, or <a href='tel:+255763968849'>+255763968849</a>. You can also reach them via email at <a href='mailto:kizitasoft805@gmail.com'>kizitasoft805@gmail.com</a> or <a href='mailto:kizitasoft@gmail.com'>kizitasoft@gmail.com</a>.",
    }

    return render(request, "churchmember/chatbot.html", {"user": user, "faq": faq})


def public_chatbot_view(request):
    faq = {
        "How can I request an account?": "You can request an account by using the request account page and entering your member ID.",
        "How can I see the posts?": "You can view church posts/news from the posts section.",
        "Can I create posts?": "No. Public users and normal members can only view church posts/news.",
        "How can I recover a forgotten username & password?": "Use the forgot password page and follow the reset steps.",
        "How can I see the church in the map & my location?": "Use the map section to view the church location and your current location.",
        "How can I see and create my comments and likes?": "You can comment and like posts using the message and heart icons where allowed.",
        "How can I get more support?": "You can get more support by contacting the church directly via email at <a href='mailto:kigangomkwawa123@gmail.com'>kigangomkwawa123@gmail.com</a> or by calling <a href='tel:+255767972343'>+255767972343</a>.",
        "Where can I get services like this?": "You can get services like this by contacting Kizitasoft Company Limited at <a href='tel:+255762023662'>+255762023662</a>, <a href='tel:+255741943155'>+255741943155</a>, or <a href='tel:+255763968849'>+255763968849</a>. You can also reach them via email at <a href='mailto:kizitasoft805@gmail.com'>kizitasoft805@gmail.com</a> or <a href='mailto:kizitasoft@gmail.com'>kizitasoft@gmail.com</a>.",
    }

    return render(request, "churchmember/public_chatbot.html", {"faq": faq})


@login_required
@admin_required
def admin_chatbot_view(request):
    faq = {
        "How can I register a church member?": (
            "You can register a member by going to the Member List page. "
            "Click on the Members box from your dashboard (Admin/Superuser), "
            "or use the toggle button (three bars icon) to access Members. "
            "Then click 'Create New Member' and fill out the form."
        ),
        "How can I register leaders?": (
            "Go to the Leaders page and click 'Create New Leader'. "
            "Fill in the leader's credentials and save."
        ),
        "How can I send messages and notifications to church members?": (
            "Navigate to the Notifications page and click 'Send SMS & Notification'. "
            "Fill in the title, message, select recipients, and send."
        ),
        "How can I create the church location on the map?": (
            "Go to Settings > Church Location. Click the '+' icon to open the map. "
            "Select the location, and the latitude/longitude will be saved automatically."
        ),
        "What is Finance specialized with?": "Finance manages all aspects related to the church's income and financial records.",
        "Am I required to update settings all the time?": "No, only when necessary. For example, update the current year when a new year starts.",
        "What is Sacraments based on?": "Sacraments manage records for Baptism, First Communion, Confirmation, and Marriage.",
        "What rules should I follow when registering a church member?": (
            "Ensure logical consistency: "
            "- A member with First Communion must be baptized. "
            "- A married member should be confirmed and have received sacraments in sequence."
        ),
        "What if I make mistakes when registering or saving data?": (
            "You can correct mistakes by clicking the 'Edit' (pencil) icon, making changes, and saving the update."
        ),
        "What do the Eye, Pencil, and Trash icons mean?": "👁️ Eye: View details\n✏️ Pencil: Edit/Update\n🗑️ Trash: Delete the record",
        "How can I get more support?": (
            "📧 Email: <a href='mailto:kigangomkwawa123@gmail.com'>kigangomkwawa123@gmail.com</a><br>"
            "📞 Call: <a href='tel:+255767972343'>+255767972343</a>"
        ),
        "Where can I get services like this?": (
            "Contact Kizita Soft Limited:<br>"
            "📞 <a href='tel:+255762023662'>+255762023662</a>, "
            "<a href='tel:+255741943155'>+255741943155</a>, "
            "<a href='tel:+255763968849'>+255763968849</a><br>"
            "📧 Email: <a href='mailto:kizitasoft805@gmail.com'>kizitasoft805@gmail.com</a>, "
            "<a href='mailto:kizitasoft@gmail.com'>kizitasoft@gmail.com</a>"
        ),
    }

    return render(request, "churchmember/admin_chatbot.html", {"faq": faq})


@login_required
def secretary_chatbot_view(request):
    faq = {
        "How can I register a church member?": (
            "You can register a member by going to the Member List page. "
            "Click on the Members box from your dashboard (Admin/Superuser), "
            "or use the toggle button (three bars icon) to access Members. "
            "Then click 'Create New Member' and fill out the form."
        ),
        "How can I register leaders?": (
            "Go to the Leaders page and click 'Create New Leader'. "
            "Fill in the leader's credentials and save."
        ),
        "How can I send messages and notifications to church members?": (
            "Navigate to the Notifications page and click 'Send SMS & Notification'. "
            "Fill in the title, message, select recipients, and send."
        ),
        "How can I create the church location on the map?": (
            "Go to Settings > Church Location. Click the '+' icon to open the map. "
            "Select the location, and the latitude/longitude will be saved automatically."
        ),
        "What is Finance specialized with?": "Finance manages all aspects related to the church's income and financial records.",
        "Am I required to update settings all the time?": "No, only when necessary. For example, update the current year when a new year starts.",
        "What is Sacraments based on?": "Sacraments manage records for Baptism, First Communion, Confirmation, and Marriage.",
        "What rules should I follow when registering a church member?": (
            "Ensure logical consistency: "
            "- A member with First Communion must be baptized. "
            "- A married member should be confirmed and have received sacraments in sequence."
        ),
        "What if I make mistakes when registering or saving data?": (
            "You can correct mistakes by clicking the 'Edit' (pencil) icon, making changes, and saving the update."
        ),
        "What do the Eye, Pencil, and Trash icons mean?": "👁️ Eye: View details\n✏️ Pencil: Edit/Update\n🗑️ Trash: Delete the record",
        "How can I get more support?": (
            "📧 Email: <a href='mailto:kigangomkwawa123@gmail.com'>kigangomkwawa123@gmail.com</a><br>"
            "📞 Call: <a href='tel:+255767972343'>+255767972343</a>"
        ),
        "Where can I get services like this?": (
            "Contact Kizita Soft Limited:<br>"
            "📞 <a href='tel:+255762023662'>+255762023662</a>, "
            "<a href='tel:+255741943155'>+255741943155</a>, "
            "<a href='tel:+255763968849'>+255763968849</a><br>"
            "📧 Email: <a href='mailto:kizitasoft805@gmail.com'>kizitasoft805@gmail.com</a>, "
            "<a href='mailto:kizitasoft@gmail.com'>kizitasoft@gmail.com</a>"
        ),
    }

    return render(request, "secretary/churchmember/chatbot.html", {"faq": faq})


@login_required
def accountant_chatbot_view(request):
    faq = {
        "How can I register a church member?": (
            "You can register a member by going to the Member List page. "
            "Click on the Members box from your dashboard (Admin/Superuser), "
            "or use the toggle button (three bars icon) to access Members. "
            "Then click 'Create New Member' and fill out the form."
        ),
        "How can I register leaders?": (
            "Go to the Leaders page and click 'Create New Leader'. "
            "Fill in the leader's credentials and save."
        ),
        "How can I send messages and notifications to church members?": (
            "Navigate to the Notifications page and click 'Send SMS & Notification'. "
            "Fill in the title, message, select recipients, and send."
        ),
        "How can I create the church location on the map?": (
            "Go to Settings > Church Location. Click the '+' icon to open the map. "
            "Select the location, and the latitude/longitude will be saved automatically."
        ),
        "What is Finance specialized with?": "Finance manages all aspects related to the church's income and financial records.",
        "Am I required to update settings all the time?": "No, only when necessary. For example, update the current year when a new year starts.",
        "What is Sacraments based on?": "Sacraments manage records for Baptism, First Communion, Confirmation, and Marriage.",
        "What rules should I follow when registering a church member?": (
            "Ensure logical consistency: "
            "- A member with First Communion must be baptized. "
            "- A married member should be confirmed and have received sacraments in sequence."
        ),
        "What if I make mistakes when registering or saving data?": (
            "You can correct mistakes by clicking the 'Edit' (pencil) icon, making changes, and saving the update."
        ),
        "What do the Eye, Pencil, and Trash icons mean?": "👁️ Eye: View details\n✏️ Pencil: Edit/Update\n🗑️ Trash: Delete the record",
        "How can I get more support?": (
            "📧 Email: <a href='mailto:kigangomkwawa123@gmail.com'>kigangomkwawa123@gmail.com</a><br>"
            "📞 Call: <a href='tel:+255767972343'>+255767972343</a>"
        ),
        "Where can I get services like this?": (
            "Contact Kizita Soft Limited:<br>"
            "📞 <a href='tel:+255762023662'>+255762023662</a>, "
            "<a href='tel:+255741943155'>+255741943155</a>, "
            "<a href='tel:+255763968849'>+255763968849</a><br>"
            "📧 Email: <a href='mailto:kizitasoft805@gmail.com'>kizitasoft805@gmail.com</a>, "
            "<a href='mailto:kizitasoft@gmail.com'>kizitasoft@gmail.com</a>"
        ),
    }

    return render(request, "accountant/churchmember/chatbot.html", {"faq": faq})
