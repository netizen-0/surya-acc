from telethon import events, Button
from client_session import client
from database import db
from config import CURRENCY, ADMINS
from utils.ui import safe_edit, DIVIDER
import os
import sys
import platform
from datetime import datetime, timezone


def _home_text(full_name: str) -> str:
    return (
        f"**SURYA ACCOUNT STORE**\n"
        f"{DIVIDER}\n\n"
        f"Hi **{full_name}**,\n"
        "Welcome to our trusted digital store.\n\n"
        "**Why choose us**\n"
        "- Trusted & Verified Seller\n"
        "- Instant Auto-Delivery\n"
        "- 100% Secure Payments\n"
        "- Refer & Earn Surya Coins\n\n"
        f"{DIVIDER}\n"
        "Choose an option below:"
    )


def _home_buttons():
    # Keep high-traffic actions at the top.
    return [
        [Button.inline("Shop", b"shop_home"), Button.inline("Add Funds", b"deposit")],
        [Button.inline("Profile", b"profile"), Button.inline("Referrals", b"referral")],
        [Button.inline("Support", b"support"), Button.inline("Rules", b"view_rules")],
        [Button.url("How to buy", "https://t.me/bmw_id_stock"), Button.url("BMW Service", "https://t.me/ID_SELLER_OFFICIAL")],
    ]


def _file_mtime_utc(path: str) -> str:
    try:
        ts = os.path.getmtime(path)
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    except Exception:
        return "unknown"


@client.on(events.NewMessage(pattern=r"(?i)^/build(?:@\w+)?$"))
async def build_info_handler(event):
    # Debug helper to verify which code is actually running on Heroku.
    if not event.is_private:
        return
    if event.sender_id not in ADMINS:
        return

    dyno = os.getenv("DYNO", "")
    env = f"HEROKU ({dyno})" if dyno else "LOCAL"
    msg = (
        f"**BUILD INFO**\n"
        f"{DIVIDER}\n\n"
        f"**Env:** `{env}`\n"
        f"**Python:** `{sys.version.split()[0]}`\n"
        f"**Platform:** `{platform.platform()}`\n"
        f"**start.py mtime (UTC):** `{_file_mtime_utc(__file__)}`\n"
        f"**main.py mtime (UTC):** `{_file_mtime_utc(os.path.join(os.path.dirname(__file__), '..', 'main.py'))}`\n"
    )
    await event.respond(msg)

@client.on(events.NewMessage(pattern='(?i)/start'))
async def start_handler(event):
    # Prevent other generic handlers from also reacting to /start (can cause double replies).
    if hasattr(event, "stop_propagation"):
        try:
            event.stop_propagation()
        except Exception:
            pass

    # Keep /start in private chat to avoid group middleware conflicts.
    if not event.is_private:
        return

    sender = await event.get_sender()
    user_id = sender.id
    username = sender.username or ""
    full_name = f"{sender.first_name} {sender.last_name or ''}".strip()
    
    # Check for referral parameter
    # Format: /start REFERRER_ID
    referrer_id = None
    if event.message.text and len(event.message.text.split()) > 1:
        try:
            referrer_id = int(event.message.text.split()[1])
            # Don't let users refer themselves
            if referrer_id == user_id:
                referrer_id = None
        except:
            pass
    
    # Register user with referrer if new
    db.add_user(user_id, username, full_name, referrer_id)

    await event.respond(_home_text(full_name), buttons=_home_buttons())


@client.on(events.CallbackQuery(pattern=b"back_home"))
async def back_home_handler(event):
    sender = await event.get_sender()
    full_name = f"{sender.first_name} {sender.last_name or ''}".strip()

    # Same menu as /start (kept in one place to prevent accidental removal).
    await safe_edit(event, _home_text(full_name), buttons=_home_buttons())


@client.on(events.CallbackQuery(pattern=b"support"))
async def support_handler(event):
    msg = (
        f"**CUSTOMER SUPPORT**\n"
        f"{DIVIDER}\n\n"
        "Need help? Our team is online!\n\n"
        "**We can help with:**\n"
        "- Deposits & Balance\n"
        "- Login Issues\n"
        "- Bulk Orders\n\n"
        "**Support Bot:** @Bmw_huu1\n"
        "**Hours:** 10:00 AM - 10:00 PM IST"
    )
    
    buttons = [
        [Button.url("Contact Now", "https://t.me/Bmw_huu1")],
        [Button.inline("Main Menu", b"back_home")]
    ]
    await safe_edit(event, msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=b"view_rules"))
async def rules_handler(event):
    msg = (
        f"**RULES & GUIDELINES**\n"
        f"{DIVIDER}\n\n"
        "**1) Secure your accounts**\n"
        "- Change 2-step verification immediately\n"
        "- Update recovery email address\n"
        "- Change login email (if enabled)\n"
        "- Terminate other devices after 24 hours\n\n"
        "**2) Prohibited activities**\n"
        "- No spam or mass messaging\n"
        "- No promotion or advertising\n"
        "- No illegal activities\n"
        "- No harassment or abuse\n\n"
        "**3) Refund policy**\n"
        "- All deposits are non-refundable.\n"
        "- No refunds after account delivery.\n"
        "- Refund decisions are final and at the discretion of the **Surya Team**."
    )
           
    buttons = [[Button.inline("Back", b"back_home")]]
    await safe_edit(event, msg, buttons=buttons)
