from telethon import events, Button
from client_session import client
from database import db
from config import CURRENCY, USD_SYMBOL, EXCHANGE_RATE, ADMINS, LOG_CHANNEL_ID, SOLD_LOG_GROUP_ID, DEFAULT_ACCOUNT_PASSWORD
import json
import asyncio
import os
import io
import tempfile
import time
from utils.session import check_otp_status, is_session_valid, logout_current_authorization
from utils.log_manager import send_log
from utils.ui import safe_edit, DIVIDER

def is_admin(user_id):
    return user_id in ADMINS

# State for Shop (e.g. Custom Quantity)
# State for Shop (e.g. Custom Quantity)
shop_states = {}
MAX_REPLACEMENT_ATTEMPTS = 3
QR_IMAGE_PATH = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "qr_code.jpg"))

FEEDBACK_MSG_STANDARD = (f"> Thanks for trusting & Dealing with us 🤝\n\n"
                        f"Join Our channel and Stay away From scammers\n"
                        f"📈 **Be Updated of everything**\n"
                        f"➖➖➖➖➖\n"
                        f"➡ VOUCHES ~ @BMW_PROFF\n"
                        f"➡ Support ~ @Bmw_huu1\n\n"
                        f"🗤 **Drop Review/Vouch and Rating out of 10 on our Deal** 👇")

FEEDBACK_MSG_SESSION = (f"> Thanks for trusting & Dealing with us 🤝\n\n"
                       f"Join Our channel and Stay away From scammers\n"
                       f"📈 **Be Updated of everything**\n"
                       f"➖➖➖➖➖\n"
                       f"➡ VOUCHES ~ @BMW_PROFF\n"
                       f"➡ Service ~ @ID_SELLER_OFFICIAL\n"
                       f"➡ Support ~ @Bmw_huu1\n\n"
                       f"🗤 **Drop Review/Vouch and Rating out of 10 on our Deal** 👇")


def _parse_stock_item(item):
    try:
        parsed = json.loads(item)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return {"data": str(item)}


def _serialize_session_item(item_dict):
    if item_dict.get("type") == "session":
        if not item_dict.get("password"):
            item_dict["password"] = DEFAULT_ACCOUNT_PASSWORD
    return json.dumps(item_dict)

def _format_session_export_line(item_dict):
    phone = item_dict.get("phone", "")
    session_str = item_dict.get("session", "")
    password = item_dict.get("password") or DEFAULT_ACCOUNT_PASSWORD
    return f"{phone} | {session_str} | {password}"

def _extract_session_strings(items_list):
    sessions = []
    for item in items_list:
        try:
            parsed = json.loads(item)
            if isinstance(parsed, dict) and parsed.get("type") == "session":
                session_str = parsed.get("session")
                if session_str:
                    sessions.append(session_str)
        except Exception:
            continue
    return sessions


def _parse_command(raw_text: str) -> str:
    raw_text = (raw_text or "").strip()
    if not raw_text:
        return ""
    first = raw_text.split(maxsplit=1)[0]
    if not first.startswith("/"):
        return ""
    return first.split("@", 1)[0].lower()


def _build_sale_log_text_content(items_list):
    text_content = ""
    for idx, item in enumerate(items_list):
        text_content += f"--- Item {idx+1} ---\n"
        try:
            j = json.loads(item)
            if isinstance(j, dict):
                if "phone" in j:
                    text_content += f"Phone: {j['phone']}\n"
                if "session" in j:
                    text_content += f"Session: {j['session']}\n"
                if "password" in j:
                    text_content += f"Password: {j['password']}\n"
                for k, v in j.items():
                    if k not in ["phone", "session", "password", "type"]:
                        text_content += f"{k}: {v}\n"
            else:
                text_content += f"{item}\n"
        except Exception:
            text_content += f"{item}\n"
        text_content += "\n"
    return text_content


async def _send_sensitive_sale_log(
    user_id,
    username,
    prod_name,
    prod_id,
    qty,
    stock_left,
    invalid_count,
    repaired_count,
    items_list,
):
    if not SOLD_LOG_GROUP_ID:
        return

    sensitive_msg = (
        f"🔐 **NEW SALE (DETAILED)**\n\n"
        f"👤 Buyer: `{username}` (`{user_id}`)\n"
        f"📦 Product: `{prod_name}` (`{prod_id}`)\n"
        f"🔢 Quantity: `{qty}`\n"
        f"📉 Stock Left: `{stock_left}`\n"
        f"🧩 Invalid Sessions Found: `{invalid_count}`\n"
        f"🔁 Auto Replaced: `{repaired_count}`\n"
    )

    text_content = _build_sale_log_text_content(items_list)

    try:
        if len(text_content) > 3000:
            f = io.BytesIO(text_content.encode("utf-8"))
            f.name = f"sale_{user_id}_{prod_id}.txt"
            await send_log(client, "sold", sensitive_msg, file=f)
        else:
            await send_log(client, "sold", sensitive_msg + f"```\n{text_content}\n```")
    except Exception as e:
        print(f"Failed to send sensitive log: {e}")

async def _try_send_delayed_sold_log(state, user_id, items_list):
    """
    For session deliveries we delay the detailed sold-log until delivery is done
    (finish pressed / session file delivered / cancel fallback).
    """
    try:
        meta = (state or {}).get("sold_log_meta") or {}
        if meta and not (state or {}).get("sold_log_sent"):
            await _send_sensitive_sale_log(
                user_id=meta.get("user_id", user_id),
                username=meta.get("username", f"[{user_id}]"),
                prod_name=meta.get("prod_name", "Unknown"),
                prod_id=meta.get("prod_id", (state or {}).get("prod_id")),
                qty=meta.get("qty", len(items_list) if items_list else 0),
                stock_left=meta.get("stock_left", (state or {}).get("stock_left", 0)),
                invalid_count=(state or {}).get("invalid_count", 0),
                repaired_count=(state or {}).get("repaired_count", 0),
                items_list=items_list or [],
            )
            state["sold_log_sent"] = True
    except Exception as e:
        print(f"Failed to send delayed sold log: {e}")

async def _deliver_sessions_as_file(event, user_id, state):
    items = (state or {}).get("items", [])
    if not items:
        await event.respond("❌ No items to deliver.")
        try:
            del shop_states[user_id]
        except Exception:
            pass
        return

    lines = []
    for item in items:
        parsed = _parse_stock_item(item)
        if parsed.get("type") == "session":
            lines.append(_format_session_export_line(parsed))
        else:
            lines.append(str(item))

    content = "\n".join(lines)
    f = io.BytesIO(content.encode("utf-8"))
    f.name = f"order_{user_id}_{(state or {}).get('prod_id')}_{int(time.time())}.txt"

    user = db.get_user(user_id)
    balance = user[3] if user else 0

    msg = (
        "**PURCHASE SUCCESS**\n"
        f"{DIVIDER}\n\n"
        f"**Quantity:** {len(items)}\n"
        "**Your session file is attached below.**\n\n"
        f"**Remaining Balance:** {CURRENCY}{balance}"
    )
    await safe_edit(event, msg, buttons=[[Button.inline("Back to Home", b"back_home")]])
    await client.send_file(event.chat_id, f, caption="Here are your sessions.")

    await _try_send_delayed_sold_log(state, user_id, items)

    await asyncio.sleep(1)
    await _start_remove_devices_flow(event, user_id, items, FEEDBACK_MSG_SESSION)

async def _start_remove_devices_flow(event, user_id, items_list, feedback_msg):
    sessions = _extract_session_strings(items_list)
    if not sessions:
        await client.send_message(event.chat_id, feedback_msg)
        shop_states[user_id] = {"state": "waiting_feedback"}
        return

    shop_states[user_id] = {
        "state": "rmdev_prompt_1",
        "sessions": sessions,
        "feedback_msg": feedback_msg
    }

    msg = ("**ORDER COMPLETE**\n"
           "---------------------\n\n"
           "Do you want us to log out the delivered session for all accounts?\n"
           "This only removes the session file we used (the one you received).\n"
           "Your current Telegram device will NOT be logged out.\n\n"
           "Proceed?")
    buttons = [
        [Button.inline("✅ Yes, log out session", b"rmdev_yes")],
        [Button.inline("❌ Skip", b"rmdev_skip")]
    ]
    try:
        await event.edit(msg, buttons=buttons)
    except Exception:
        await event.respond(msg, buttons=buttons)


async def _repair_session_items(prod_id, items_list, user_id):
    """
    Validate session items and replace invalid sessions automatically from remaining stock.
    """
    repaired_items = []
    replaced_count = 0
    invalid_phones = []

    for raw_item in items_list:
        current_item = _parse_stock_item(raw_item)
        if current_item.get("type") != "session":
            repaired_items.append(raw_item)
            continue

        current_item["password"] = current_item.get("password") or DEFAULT_ACCOUNT_PASSWORD
        session_ok = await is_session_valid(current_item.get("session", ""))

        if session_ok:
            repaired_items.append(_serialize_session_item(current_item))
            continue

        invalid_phones.append(current_item.get("phone", "Unknown"))
        replacement_found = False
        for _ in range(MAX_REPLACEMENT_ATTEMPTS):
            replacement_raw = db.consume_unsold_stock(prod_id)
            if not replacement_raw:
                break
            replacement_item = _parse_stock_item(replacement_raw)
            if replacement_item.get("type") != "session":
                continue
            replacement_item["password"] = replacement_item.get("password") or DEFAULT_ACCOUNT_PASSWORD
            if await is_session_valid(replacement_item.get("session", "")):
                repaired_items.append(_serialize_session_item(replacement_item))
                replaced_count += 1
                replacement_found = True
                break

        if not replacement_found:
            repaired_items.append(_serialize_session_item(current_item))

    if replaced_count or invalid_phones:
        log_msg = (
            f"⚙️ **SESSION HEALTH REPORT**\n\n"
            f"👤 User: `{user_id}`\n"
            f"📦 Product ID: `{prod_id}`\n"
            f"❌ Invalid found: `{len(invalid_phones)}`\n"
            f"🔁 Auto-replaced: `{replaced_count}`\n"
            f"🧾 Invalid IDs: `{', '.join(invalid_phones[:12])}`"
        )
        await send_log(client, "alert", log_msg)

    return repaired_items, replaced_count, len(invalid_phones)

# --- Shop Navigation ---
@client.on(events.CallbackQuery(pattern=b"shop_home"))
async def shop_home(event):
    admin_flag = is_admin(event.sender_id)
    categories = db.get_active_categories(is_admin=admin_flag)

    buttons = []
    # Create buttons for each category
    if categories:
        for cat in categories:
            cat_id, cat_name = cat
            buttons.append([Button.inline(f"{cat_name}", f"cat_{cat_id}")])

    # Permanent option (not tied to stock)
    buttons.append([Button.inline("📺 YouTube Premium", b"shop_yt_premium")])
    
    buttons.append([Button.inline("🔙 Back", b"back_home")])
    
    if categories:
        msg = (f"**SHOP CATEGORIES**\n"
               f"━━━━━━━━━━━━━━━━━━━━\n\n"
               f"Choose a category below to continue.")
    else:
        msg = (f"**SHOP**\n"
               f"━━━━━━━━━━━━━━━━━━━━\n\n"
               f"No stock categories are available right now.\n"
               f"You can still purchase **YouTube Premium** below.")
    
    await event.edit(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=b"shop_yt_premium"))
async def shop_yt_premium(event):
    msg = (
        "**YOUTUBE PREMIUM**\n"
        f"{DIVIDER}\n\n"
        "1) Scan the QR and complete payment of 20 INR.\n"
        "2) Send your payment screenshot to @bmw_huu1.\n\n"
        "After payment is verified, we’ll provide/activate your YouTube Premium."
    )

    if os.path.exists(QR_IMAGE_PATH):
        await client.send_file(
            event.chat_id,
            QR_IMAGE_PATH,
            caption=msg,
            buttons=[[Button.inline("🔙 Back to Shop", b"shop_home")]],
        )
        await event.answer()
        return

    await event.edit(
        msg + "\n\n❌ QR image not found. Please contact support.",
        buttons=[[Button.inline("🔙 Back to Shop", b"shop_home")]],
    )

# --- Category View (List Products) ---
@client.on(events.CallbackQuery(pattern=r"cat_(\d+)"))
async def category_view(event):
    cat_id = int(event.data.decode().split('_')[1])
    admin_flag = is_admin(event.sender_id)
    products = db.get_active_products(cat_id, is_admin=admin_flag)
    
    if not products:
        await event.answer("No products with stock available in this category.", alert=True)
        return

    buttons = []
    # Get user currency preference
    user = db.get_user(event.sender_id)
    # Default to INR if user not found (shouldn't happen) or currency is None
    currency = user[4] if (user and len(user) > 4) else "INR" 

    for prod in products:
        prod_id, _, name, _, price, _ = prod  # last _ is cat_discount
        
        # Calculate USDT price
        usd_price = "{:.2f}".format(price / EXCHANGE_RATE)
        display_price = f"₹{price} | ${usd_price}"
        
        buttons.append([Button.inline(f"{name} - {display_price}", f"prod_{prod_id}")])
    
    buttons.append([Button.inline("🔙 Back", b"shop_home")])
    
    msg = (f"**AVAILABLE ITEMS**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Select a product to view details and purchase.")
    
    await event.edit(msg, buttons=buttons)

# --- Product Details ---
@client.on(events.CallbackQuery(pattern=r"prod_(\d+)"))
async def product_view(event):
    prod_id = int(event.data.decode().split('_')[1])
    product = db.get_product(prod_id)
    
    if not product:
        await event.answer("Product not found.", alert=True)
        return
        
    _, cat_id, name, desc, price = product
    stock_count = db.get_stock_count(prod_id)
    
    # Combined Currency Display
    usd_price = "{:.2f}".format(price / EXCHANGE_RATE)
    price_str = f"₹{price} | ${usd_price}"
    
    msg = (f"**ITEM DETAILS**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"**Product:** {name}\n"
           f"**Description:**\n{desc}\n\n"
           f"**Price:** {price_str}\n"
           f"**Stock:** {stock_count} units available\n\n"
           f"━━━━━━━━━━━━━━━━━━━━")
    
    buttons = [
        [Button.inline("💳 Buy Now", f"buy_{prod_id}")],
        [Button.inline("🔙 Back", f"cat_{cat_id}")]
    ]
    
    await event.edit(msg, buttons=buttons)

# --- Buying Logic ---
# --- Buying Logic ---
@client.on(events.CallbackQuery(pattern=r"buy_(\d+)"))
async def buy_handler(event):
    prod_id = int(event.data.decode().split('_')[1])
    
    # Ask for Quantity
    buttons = [
        [Button.inline("1", f"buyq_{prod_id}_1"), Button.inline("5", f"buyq_{prod_id}_5"), Button.inline("10", f"buyq_{prod_id}_10")],
        [Button.inline("✏️ Custom Amount", f"buyqcustom_{prod_id}")],
        [Button.inline("🔙 Cancel", f"prod_{prod_id}")]
    ]
    msg = (f"**SELECT QUANTITY**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"How many units of **{db.get_product(prod_id)[2]}** would you like to purchase?")
    await event.edit(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"buyq_(\d+)_(\d+)"))
async def buy_qty_confirm(event):
    data_parts = event.data.decode().split('_')
    prod_id = int(data_parts[1])
    qty = int(data_parts[2])
    
    # Get Product, Category, and User Info
    product = db.get_product(prod_id)
    cat_id = product[1]
    name = product[2]
    price = product[4] # Base price in DB (usually INR or Base Currency)
    
    cat = db.get_category(cat_id)
    cat_name = cat[1] if cat else "General"
    
    user = db.get_user(event.sender_id)
    balance = user[3]
    currency_pref = user[4] if (user and len(user) > 4) else "INR"
    
    # Calculate Totals
    # Calculate Totals
    # Discount Precedence: User > Category > Global
    
    # 1. User Discount
    discount = db.get_discount(event.sender_id)
    discount_source = "User Special"
    
    # 2. Category Discount
    if discount == 0:
        cat_disc = db.get_category_discount(cat_id)
        if cat_disc > 0:
            discount = cat_disc
            discount_source = "Category Deal"
            
    # 3. Global Discount
    if discount == 0:
        global_disc = db.get_config("global_discount")
        if global_disc:
            try:
                discount = float(global_disc)
                discount_source = "Global Sale"
            except: pass

    total_price_base = price * qty
    discounted_price_base = total_price_base
    
    discount_text = ""
    if discount > 0:
        discounted_price_base = total_price_base * (1 - discount / 100)
        discount_text = f"\n🎉 **{discount_source}:** {discount}% OFF"
    
    # Combined Price Display
    disp_price_inr = discounted_price_base
    disp_price_usdt = "{:.2f}".format(discounted_price_base / EXCHANGE_RATE)
    
    orig_disp_inr = total_price_base
    orig_disp_usdt = "{:.2f}".format(total_price_base / EXCHANGE_RATE)
    
    currency_display = f"₹{disp_price_inr} | ${disp_price_usdt}"
    orig_display = f"₹{orig_disp_inr} | ${orig_disp_usdt}"

    # Check Stock availability for UI
    stock_count = db.get_stock_count(prod_id)
    if stock_count < qty:
        await event.answer(f"❌ Not enough stock! Only {stock_count} available.", alert=True)
        # Alert admin even at this stage
        alert_msg = (f"⚠️ **LOW STOCK ATTEMPT**\n\n"
                     f"📦 Product: **{cat_name} - {product[2]}**\n"
                     f"🛑 Stock: **{stock_count}**\n"
                     f"🔢 Qty Sought: **{qty}**\n"
                     f"👤 User: `{event.sender_id}`\n\n"
                     f"Please restock soon! ⚡")
        for admin_id in ADMINS:
            try: await client.send_message(admin_id, alert_msg)
            except Exception as e: print(f"Failed admin alert: {e}")
        try: await send_log(client, "alert", alert_msg)
        except Exception as e: print(f"Failed log alert: {e}")
        return

    buttons = [
        [Button.inline(f"✅ Pay {currency_display}", f"confirm_{prod_id}_{qty}")],
        [Button.inline("❌ Cancel", f"prod_{prod_id}")]
    ]
    
    price_line = f"• **Price:** {currency_display}"
    if discount > 0:
        price_line = f"• **Price:** ~~{orig_display}~~ ➡️ **{currency_display}**"

    # Balance display logic
    if currency_pref == "USDT":
        disp_balance = f"${'{:.2f}'.format(balance / EXCHANGE_RATE)}"
        disp_after = f"${'{:.2f}'.format((balance - discounted_price_base) / EXCHANGE_RATE)}"
    else:
        disp_balance = f"₹{balance}"
        disp_after = f"₹{balance - discounted_price_base}"

    msg = (f"**CONFIRM PURCHASE**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"**Category:** {cat_name}\n"
           f"**Quantity:** {qty} units\n"
           f"{price_line}{discount_text}\n\n"
           f"**Your Balance:** {disp_balance}\n"
           f"**After Purchase:** {disp_after}\n\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"**You will receive:**\n"
           f"• Phone number for Telegram login\n"
           f"• OTP code automatically detected\n"
           f"• Account password (if applicable)\n\n"
           f"**Important:** Please be ready to login immediately after confirmation!")
           
    await event.edit(msg, buttons=buttons)


@client.on(events.CallbackQuery(pattern=r"confirm_(\d+)_(\d+)"))
async def confirm_buy(event):
    user_id = event.sender_id
    data_parts = event.data.decode().split('_')
    prod_id = int(data_parts[1])
    qty = int(data_parts[2])
    
    data, message = db.buy_item(user_id, prod_id, quantity=qty)
    
    if data:
        # Success!
        
        # --- Post-Purchase Logic (Immediate) ---
        
        # 1. Normalize data to list for processing
        items_list = data if isinstance(data, list) else [data]
        repaired_count = 0
        invalid_count = 0

        is_session_batch = False
        try:
            first_item = _parse_stock_item(items_list[0])
            is_session_batch = first_item.get("type") == "session"
        except Exception:
            is_session_batch = False

        if is_session_batch:
            items_list, repaired_count, invalid_count = await _repair_session_items(prod_id, items_list, user_id)
        
        # 2. Award Referral Commission
        user_data = db.get_user(user_id)
        if user_data and len(user_data) > 8 and user_data[8]:
            referrer_id = user_data[8]
            prod_info = db.get_product(prod_id)
            base_price = prod_info[4]
            total_purchase = base_price * qty
            commission = total_purchase * 0.08
            db.add_deg_coins(referrer_id, commission)
            
            try:
                buyer_name = f"{user_data[2]}" if user_data[2] else f"User {user_id}"
                ref_stats = db.get_referral_stats(referrer_id)
                notify_msg = (f"**REFERRAL EARNING**\n"
                              f"━━━━━━━━━━━━━━━━━━━━\n\n"
                              f"You earned `{commission:.1f}` Surya Coins!\n\n"
                              f"**Referred User:** {buyer_name}\n"
                              f"**Purchase Amount:** ₹{total_purchase:.2f}\n"
                              f"**Your Commission:** {commission:.1f} coins\n\n"
                              f"━━━━━━━━━━━━━━━━━━━━\n"
                              f"**YOUR STATS:**\n"
                              f"• Total Coins: `{ref_stats['deg_coins']:.1f}`\n"
                              f"• Total Earned: `{ref_stats['total_coins_earned']:.1f}`\n\n"
                              f"Keep sharing to earn more! 🚀")
                await client.send_message(referrer_id, notify_msg)
                
                # Notify Admin
                for admin_id in ADMINS:
                     try:
                         await client.send_message(admin_id,
                             f"ℹ️ **Referral Commission Log**\n\n"
                             f"👤 User: {buyer_name} (`{user_id}`)\n"
                             f"🛒 Purchase: {prod_info[2]}\n"
                             f"💸 Comm: {commission:.1f} coins\n"
                             f"👥 Ref By: `{referrer_id}`"
                         )
                     except Exception: pass
                     
            except Exception as e:
                print(f"Failed to notify referrer: {e}")

        # 3. Sale Logging & Stock Alerts
        prod_info = db.get_product(prod_id)
        prod_name = prod_info[2]
        user_info = db.get_user(user_id)
        username = f"@{user_info[1]}" if user_info[1] else f"[{user_id}]"

        # Check Stock Level Alert
        new_stock = db.get_stock_count(prod_id)
        if new_stock == 0:
             alert_msg = (f"⚠️ **STOCK FINISHED ALERT**\n\n"
                          f"📦 Product: `{prod_name}`\n"
                          f"🛑 Status: **OUT OF STOCK**\n\n"
                          f"Please restock soon! ⚡")
             for admin_id in ADMINS:
                  try: await client.send_message(admin_id, alert_msg)
                  except Exception as e: print(f"Failed admin alert: {e}")
             try: await send_log(client, "alert", alert_msg)
             except Exception as e: print(f"Failed log alert: {e}")

        # Sale Log
        pending_sold_meta = None
        if is_session_batch:
            pending_sold_meta = {
                "user_id": user_id,
                "username": username,
                "prod_name": prod_name,
                "prod_id": prod_id,
                "qty": qty,
                "stock_left": new_stock,
            }
        else:
            await _send_sensitive_sale_log(
                user_id=user_id,
                username=username,
                prod_name=prod_name,
                prod_id=prod_id,
                qty=qty,
                stock_left=new_stock,
                invalid_count=invalid_count,
                repaired_count=repaired_count,
                items_list=items_list,
            )

        # --- Delivery Flow ---
        
        # Check if items are sessions
        is_session = False
        try:
            item_json = json.loads(items_list[0])
            if isinstance(item_json, dict) and item_json.get("type") == "session":
                is_session = True
        except (json.JSONDecodeError, TypeError):
            pass

        # Delivery logic
        user = db.get_user(user_id)
        balance = user[3]

        if is_session:
            # Session flow
            if len(items_list) > 10:
                shop_states[user_id] = {
                    "state": "choose_delivery",
                    "items": items_list,
                    "total": len(items_list),
                    "prod_id": prod_id,
                    "sold_log_meta": pending_sold_meta,
                    "sold_log_sent": False,
                    "invalid_count": invalid_count,
                    "repaired_count": repaired_count,
                    "stock_left": new_stock,
                    "otp_checked_indices": set(),
                }
                await event.edit(
                    "**LARGE ORDER DETECTED**\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    "You ordered more than 10 accounts.\n"
                    "Choose how you want delivery:\n\n"
                    "• **Session File** (fast, all at once)\n"
                    "• **Inline OTP** (step-by-step)\n",
                    buttons=[
                        [Button.inline("📁 Session File", b"deliver_session_file")],
                        [Button.inline("🔐 Inline OTP", b"deliver_inline_otp")],
                        [Button.inline("❌ Cancel (Send file)", b"cancel_delivery")]
                    ]
                )
                return

            shop_states[user_id] = {
                "state": "delivery_session", 
                "items": items_list, 
                "idx": 0,
                "total": len(items_list),
                "prod_id": prod_id,
                "sold_log_meta": pending_sold_meta,
                "sold_log_sent": False,
                "invalid_count": invalid_count,
                "repaired_count": repaired_count,
                "stock_left": new_stock,
                "otp_checked_indices": set(),
            }
            await deliver_next_session(event, user_id)
            return

        else:
            # Normal Item Flow
            clean_items = []
            for item in items_list:
                try:
                    j = json.loads(item)
                    if isinstance(j, dict):
                        line = j.get("data", "")
                        pwd = j.get("password") or DEFAULT_ACCOUNT_PASSWORD
                        if pwd:
                            line += f" | Password: {pwd}"
                        clean_items.append(line)
                    else:
                        clean_items.append(f"{item} | Password: {DEFAULT_ACCOUNT_PASSWORD}")
                except:
                    clean_items.append(f"{item} | Password: {DEFAULT_ACCOUNT_PASSWORD}")

            if len(clean_items) > 1:
                tmp_path = None
                try:
                    with tempfile.NamedTemporaryFile(
                        "w",
                        delete=False,
                        encoding="utf-8",
                        suffix=".txt",
                        prefix=f"order_{user_id}_{prod_id}_"
                    ) as tmp:
                        for item in clean_items:
                            tmp.write(f"{item}\n")
                        tmp_path = tmp.name

                    msg = (
                        "**PURCHASE SUCCESS**\n"
                        f"{DIVIDER}\n\n"
                        f"**Quantity:** {qty}\n"
                        "**Your items are attached in the file below.**\n\n"
                        f"**Remaining Balance:** {CURRENCY}{balance}"
                    )
                    await safe_edit(event, msg, buttons=[[Button.inline("Back to Home", b"back_home")]])

                    await client.send_file(event.chat_id, tmp_path, caption="Here are your items.")
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        os.remove(tmp_path)
            else:
                item_data = items_list[0]
                display_text = ""
                try:
                    j = json.loads(item_data)
                    if isinstance(j, dict):
                        display_text = f"`{j.get('data')}`"
                        pwd = j.get("password") or DEFAULT_ACCOUNT_PASSWORD
                        if pwd:
                            display_text += f"\n**Password:** `{pwd}`"
                    else:
                        display_text = f"`{item_data}`\n**Password:** `{DEFAULT_ACCOUNT_PASSWORD}`"
                except:
                    display_text = f"`{item_data}`\n**Password:** `{DEFAULT_ACCOUNT_PASSWORD}`"
                    
                msg = (
                    "**PURCHASE SUCCESS**\n"
                    f"{DIVIDER}\n\n"
                    f"**Item Details:**\n{display_text}\n\n"
                    f"**Remaining Balance:** {CURRENCY}{balance}"
                )
                await safe_edit(event, msg, buttons=[[Button.inline("Back to Home", b"back_home")]])
            # Feedback request for non-session items
            await asyncio.sleep(2)
            await client.send_message(event.chat_id, FEEDBACK_MSG_STANDARD)
            shop_states[user_id] = {"state": "waiting_feedback"}
    else:
        # Failure (Low balance or No stock)
        await event.answer(f"❌ Error: {message}", alert=True)
        
        # Check if it was a missing stock error to alert admin
        if "stock" in message.lower():
             prod_info = db.get_product(prod_id)
             prod_name = prod_info[2] if prod_info else f"Unknown ({prod_id})"
             alert_msg = (f"⚠️ **STOCK DEPLETED ALERT**\n\n"
                          f"📦 Product: `{prod_name}`\n"
                          f"🛑 Status: **OUT OF STOCK**\n"
                          f"👤 Attempt by: {event.sender_id}\n\n"
                          f"Please restock soon! ⚡")
             for admin_id in ADMINS:
                 try: await client.send_message(admin_id, alert_msg)
                 except Exception as e: print(f"Failed admin alert: {e}")
             try: await send_log(client, "alert", alert_msg)
             except Exception as e: print(f"Failed log alert: {e}")

@client.on(events.CallbackQuery(pattern=b"deliver_session_file"))
async def deliver_session_file_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state or state.get("state") != "choose_delivery":
        await event.answer("Order session expired.", alert=True)
        return
    await _deliver_sessions_as_file(event, user_id, state)

@client.on(events.CallbackQuery(pattern=b"deliver_inline_otp"))
async def deliver_inline_otp_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state or state.get("state") != "choose_delivery":
        await event.answer("Order session expired.", alert=True)
        return
    
    shop_states[user_id] = {
        "state": "delivery_session",
        "items": state.get("items", []),
        "idx": 0,
        "total": state.get("total", 0),
        "prod_id": state.get("prod_id"),
        "sold_log_meta": state.get("sold_log_meta"),
        "sold_log_sent": state.get("sold_log_sent", False),
        "invalid_count": state.get("invalid_count", 0),
        "repaired_count": state.get("repaired_count", 0),
        "stock_left": state.get("stock_left", 0),
        "otp_checked_indices": state.get("otp_checked_indices", set()),
    }
    await deliver_next_session(event, user_id)

@client.on(events.CallbackQuery(pattern=b"cancel_delivery"))
async def cancel_delivery_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state or state.get("state") not in ("choose_delivery", "delivery_session"):
        await event.answer("Nothing to cancel.", alert=True)
        return
    await _deliver_sessions_as_file(event, user_id, state)

async def deliver_next_session(event, user_id):
    if user_id not in shop_states: return
    state = shop_states[user_id]
    items = state["items"]
    idx = state["idx"]
    total = state["total"]
    
    if idx >= total:
        items = state.get("items", [])
        await _start_remove_devices_flow(event, user_id, items, FEEDBACK_MSG_SESSION)
        return

    # Get current item
    item_str = items[idx]
    try:
        item_json = json.loads(item_str)
        phone = item_json.get("phone", "Unknown")
        session_str = item_json.get("session")
        password = item_json.get("password")
    except:
        await event.respond("❌ Error parsing session data.")
        return

    # Navigation Buttons
    buttons = [
        [Button.inline("📩 See OTP Code", b"check_otp_now")],
    ]
    buttons.append([Button.inline("❌ Cancel (Send file)", b"cancel_delivery")])
    
    if idx < total - 1:
        buttons.append([Button.inline(f"➡️ Next Account ({idx+2}/{total})", b"next_session_delivery")])
    else:
        buttons.append([Button.inline("🏁 Finish", b"finish_session_delivery")])
    
    pass_text = f"\n🔐 **Password:** `{password}`" if password else f"\n🔐 **Password:** `{DEFAULT_ACCOUNT_PASSWORD}`"
    
    base_msg = (f"**📦 Account {idx+1}/{total}**\n\n"
                f"📱 **Phone:** `{phone}`{pass_text}\n"
                f"⏳ **Please login now.**\n\n"
                f"👇 Click the button below to check for the OTP code.")

    await event.edit(base_msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=b"check_otp_now"))
async def check_otp_handler(event):
    user_id = event.sender_id
    if user_id not in shop_states:
        await event.answer("Session flow expired.", alert=True)
        return

    state = shop_states[user_id]
    idx = state["idx"]
    items = state["items"]
    
    # Get session string again
    try:
        item_str = items[idx]
        item_json = json.loads(item_str)
        session_str = item_json.get("session")
        phone = item_json.get("phone")
    except:
        await event.answer("Error getting session.", alert=True)
        return

    await event.answer("Checking for OTP...", alert=False)
    
    status_text, otp_code = await check_otp_status(session_str)
    status_lower = (status_text or "").lower()
    session_broken = any(k in status_lower for k in ["invalid", "expired", "unauthorized"])

    if session_broken:
        prod_id = state.get("prod_id")
        replacement_done = False
        if prod_id is not None:
            for _ in range(MAX_REPLACEMENT_ATTEMPTS):
                replacement_raw = db.consume_unsold_stock(prod_id)
                if not replacement_raw:
                    break
                replacement_item = _parse_stock_item(replacement_raw)
                if replacement_item.get("type") != "session":
                    continue
                replacement_item["password"] = replacement_item.get("password") or DEFAULT_ACCOUNT_PASSWORD
                replacement_session = replacement_item.get("session", "")
                if await is_session_valid(replacement_session):
                    state["items"][idx] = _serialize_session_item(replacement_item)
                    state["repaired_count"] = state.get("repaired_count", 0) + 1
                    replacement_done = True
                    await send_log(
                        client,
                        "alert",
                        f"🔁 **AUTO SESSION REPLACED**\n\n👤 User: `{user_id}`\n📍 Slot: `{idx+1}/{state['total']}`\n📦 Product ID: `{prod_id}`"
                    )
                    await event.edit(
                        f"🔄 Session was expired/corrupted and has been auto-replaced.\n\n"
                        f"Press **See OTP Code** again for the refreshed account.",
                        buttons=[[Button.inline("📩 See OTP Code", b"check_otp_now")]]
                    )
                    return

        if not replacement_done:
            await send_log(
                client,
                "alert",
                f"⚠️ **SESSION REPAIR FAILED**\n\n👤 User: `{user_id}`\n📍 Slot: `{idx+1}/{state['total']}`\n"
                f"📦 Product ID: `{prod_id}`\n📝 Reason: `{status_text}`"
            )

    if otp_code:
        checked = state.get("otp_checked_indices")
        if not isinstance(checked, set):
            checked = set(checked) if checked else set()
        checked.add(idx)
        state["otp_checked_indices"] = checked

        # OTP Found!
        # Update message to show it
        buttons = [[Button.inline("🔁 Check OTP Again", b"check_otp_now")]]
        buttons.append([Button.inline("❌ Cancel (Send file)", b"cancel_delivery")])
        total = state["total"]
        if idx < total - 1:
             buttons.append([Button.inline(f"➡️ Next Account ({idx+2}/{total})", b"next_session_delivery")])
        else:
             buttons.append([Button.inline("🏁 Finish", b"finish_session_delivery")])
             
        pass_text = item_json.get("password")
        pass_line = f"\n🔐 **Password:** `{pass_text}`" if pass_text else f"\n🔐 **Password:** `{DEFAULT_ACCOUNT_PASSWORD}`"
        
        msg = (f"**📦 Account {idx+1}/{total}**\n\n"
                f"📱 **Phone:** `{phone}`{pass_line}\n\n"
                f"{status_text}\n\n"
                f"✅ **Login Successful!**")
        
        await event.edit(msg, buttons=buttons)

        # If this is the last account, send the delayed sold-log immediately after OTP is found
        # (so admin gets sold-id log even if user doesn't press Finish).
        if idx == total - 1:
            await _try_send_delayed_sold_log(state, user_id, state.get("items", []))
    else:
        # Not found
        await event.answer(status_text, alert=True)
 

@client.on(events.CallbackQuery(pattern=b"next_session_delivery"))
async def next_session_handler(event):
    user_id = event.sender_id
    if user_id in shop_states:
        shop_states[user_id]["idx"] += 1
        await deliver_next_session(event, user_id)

@client.on(events.CallbackQuery(pattern=b"finish_session_delivery"))
async def finish_session_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state:
        await event.answer("Order session expired.", alert=True)
        return
    items = state.get("items", [])

    checked = state.get("otp_checked_indices")
    if not isinstance(checked, set):
        checked = set(checked) if checked else set()
    total = state.get("total") or len(items)
    if total and (total - 1) not in checked:
        await event.answer("Please check OTP for the last account, then press Finish.", alert=True)
        return

    await _try_send_delayed_sold_log(state, user_id, items)

    await _start_remove_devices_flow(event, user_id, items, FEEDBACK_MSG_SESSION)


@client.on(events.CallbackQuery(pattern=b"rmdev_yes"))
async def rmdev_yes_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state or state.get("state") != "rmdev_prompt_1":
        await event.answer("Device removal prompt expired.", alert=True)
        return

    shop_states[user_id]["state"] = "rmdev_prompt_2"
    msg = ("**CONFIRM SESSION LOGOUT**\n"
           "---------------------------\n\n"
           "This will log out the delivered session only.\n"
           "Your current device will stay logged in.\n\n"
           "Are you sure you want to continue?")
    buttons = [
        [Button.inline("✅ Confirm", b"rmdev_do")],
        [Button.inline("❌ Cancel", b"rmdev_skip")]
    ]
    await event.edit(msg, buttons=buttons)


@client.on(events.CallbackQuery(pattern=b"rmdev_skip"))
async def rmdev_skip_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state or state.get("state") not in ("rmdev_prompt_1", "rmdev_prompt_2"):
        await event.answer("Device removal prompt expired.", alert=True)
        return

    feedback_msg = state.get("feedback_msg", FEEDBACK_MSG_STANDARD)
    await event.edit(
        "**Skipped session logout.**\n"
        "You can remove sessions manually in Telegram Settings > Devices.",
        buttons=[[Button.inline("Back to Home", b"back_home")]]
    )
    await client.send_message(event.chat_id, feedback_msg)
    shop_states[user_id] = {"state": "waiting_feedback"}


@client.on(events.CallbackQuery(pattern=b"rmdev_do"))
async def rmdev_do_handler(event):
    user_id = event.sender_id
    state = shop_states.get(user_id)
    if not state or state.get("state") != "rmdev_prompt_2":
        await event.answer("Device removal prompt expired.", alert=True)
        return

    sessions = state.get("sessions", [])
    feedback_msg = state.get("feedback_msg", FEEDBACK_MSG_STANDARD)

    await event.edit("Logging out delivered sessions... Please wait.")

    success_count = 0
    fail_count = 0
    fail_reasons = []
    for session_str in sessions:
        ok, err = await logout_current_authorization(session_str)
        if ok:
            success_count += 1
        else:
            fail_count += 1
            if err:
                fail_reasons.append(err)

    result_msg = (f"**Session logout complete.**\n"
                  f"Logged out delivered sessions for `{success_count}` account(s).")
    if fail_count:
        result_msg += f"\nFailed for `{fail_count}` account(s)."
        if fail_reasons:
            shown = fail_reasons[:3]
            result_msg += "\nReasons:\n- " + "\n- ".join(shown)
            if len(fail_reasons) > 3:
                result_msg += f"\n...and {len(fail_reasons) - 3} more"

    await event.edit(result_msg, buttons=[[Button.inline("Back to Home", b"back_home")]])

    if fail_count:
        try:
            await send_log(client, "alert",
                           f"⚠️ Session logout failed for `{fail_count}` account(s). User: `{user_id}`")
        except Exception:
            pass

    await client.send_message(event.chat_id, feedback_msg)
    shop_states[user_id] = {"state": "waiting_feedback"}


@client.on(events.CallbackQuery(pattern=r"buyqcustom_(\d+)"))
async def buy_q_custom(event):
    prod_id = int(event.data.decode().split('_')[1])
    shop_states[event.sender_id] = {"state": "wait_qty", "prod_id": prod_id}
    await event.respond("🔢 Enter the **Quantity** you want to buy:\n\nType /cancel to abort.")
    await event.answer()

@client.on(events.NewMessage())
async def shop_msg_handler(event):
    user_id = event.sender_id
    if user_id not in shop_states:
        return

    # Never swallow /start or /build. Users/admins use these to recover/diagnose when stuck in a wizard/state.
    cmd = _parse_command(event.raw_text or "")
    if cmd in ("/start", "/build"):
        # For non-critical states, reset so future messages aren't misinterpreted.
        try:
            state = shop_states.get(user_id, {}).get("state")
            if state in ("waiting_feedback", "wait_qty"):
                del shop_states[user_id]
        except Exception:
            pass
        return

    if hasattr(event, "stop_propagation"):
        try:
            event.stop_propagation()
        except Exception:
            pass
    
    state_data = shop_states[event.sender_id]
    state = state_data.get("state")

    if cmd == "/cancel":
        # For delivery states, don't drop the state (items are already marked sold in DB).
        # Instead, fall back to session-file delivery so the user doesn't lose their order.
        if state in ("choose_delivery", "delivery_session"):
            await event.respond("✅ Cancelling inline delivery… sending session file now.")
            await _deliver_sessions_as_file(event, event.sender_id, state_data)
            return

        # For device-removal prompts, treat /cancel as "skip".
        if state in ("rmdev_prompt_1", "rmdev_prompt_2"):
            feedback_msg = state_data.get("feedback_msg", FEEDBACK_MSG_STANDARD)
            await safe_edit(
                event,
                "**Skipped session logout.**\nYou can remove sessions manually in Telegram Settings > Devices.",
                buttons=[[Button.inline("Back to Home", b"back_home")]],
            )
            await client.send_message(event.chat_id, feedback_msg)
            shop_states[event.sender_id] = {"state": "waiting_feedback"}
            return

        try:
            del shop_states[event.sender_id]
        except Exception:
            pass
        await event.respond("✅ Cancelled.", buttons=[[Button.inline("Back to Home", b"back_home")]])
        return
    
    if state == "waiting_feedback":
        try:
             user_info = await event.get_sender()
             sender_name = user_info.first_name if user_info.first_name else "User"
             # Clean name to prevent any accidental link parsing
             sender_name = sender_name.replace("@", "").replace("[", "").replace("]", "")
             
             msg_content = event.message.text if event.message.text else "[Media]"
             lines = msg_content.splitlines()
             if lines:
                 first_line = f"> vouch:- {lines[0]}"
                 rest = "\n".join(lines[1:])
                 vouch_line = f"{first_line}\n{rest}" if rest else first_line
             else:
                 vouch_line = "> vouch:- [Media]"
             
             # Format as:
             # **Name**
             # vouch:- items got instantly!
             full_log_msg = f"**{sender_name}**\n{vouch_line}"
             
             # Send to the feedback topic as a COPY (prevents profile links and 'Forwarded from')
             if event.message.media:
                 path = await event.download_media()
                 await send_log(client, "vouch", full_log_msg, file=path)
                 if path and os.path.exists(path):
                     os.remove(path)
             else:
                 await send_log(client, "vouch", full_log_msg)
                 
             await event.respond("✅ **Thank you for your feedback!**")
        except Exception as e:
             print(f"Error forwarding feedback: {e}")
        
        del shop_states[event.sender_id]
        return

    if state_data.get("state") == "wait_qty":
        try:
            qty = int(event.text)
            if qty < 1: raise ValueError
            
            prod_id = state_data["prod_id"]
            
            # Mimic the button callback data structure to reuse that function
            # We can't call the event handler directly with a Message event easily
            # So we create a dummy event or just call logical updates.
            # Easier: Just send a new message with the confirmation
            
            # Get Product, Category, and User Info
            product = db.get_product(prod_id)
            cat_id = product[1]
            name = product[2]
            price = product[4]
            
            cat = db.get_category(cat_id)
            cat_name = cat[1] if cat else "General"
            
            user = db.get_user(event.sender_id)
            balance = user[3]
            currency_pref = user[4] if (user and len(user) > 4) else "INR"
            
            # Discount Logic
            # 1. User Discount
            discount = db.get_discount(event.sender_id)
            discount_source = "User Special"
            
            # 2. Category Discount
            if discount == 0:
                cat_disc = db.get_category_discount(cat_id)
                if cat_disc > 0:
                    discount = cat_disc
                    discount_source = "Category Deal"
            
            # 3. Global Discount
            if discount == 0:
                global_disc = db.get_config("global_discount")
                if global_disc:
                    try:
                        discount = float(global_disc)
                        discount_source = "Global Sale"
                    except: pass

            total_price_base = price * qty
            discounted_price_base = total_price_base
            
            discount_text = ""
            if discount > 0:
                discounted_price_base = total_price_base * (1 - discount / 100)
                discount_text = f"\n🎉 **{discount_source}:** {discount}% OFF"
            
            # Combined Price Display
            disp_price_inr = discounted_price_base
            disp_price_usdt = "{:.2f}".format(discounted_price_base / EXCHANGE_RATE)
            
            orig_disp_inr = total_price_base
            orig_disp_usdt = "{:.2f}".format(total_price_base / EXCHANGE_RATE)
            
            currency_display = f"₹{disp_price_inr} | ${disp_price_usdt}"
            orig_display = f"₹{orig_disp_inr} | ${orig_disp_usdt}"
            
            stock_count = db.get_stock_count(prod_id)
            if stock_count < qty:
                await event.respond(f"❌ Not enough stock! Only {stock_count} available.")
                return

            buttons = [
                [Button.inline(f"✅ Pay {currency_display}", f"confirm_{prod_id}_{qty}")],
                [Button.inline("❌ Cancel", f"prod_{prod_id}")]
            ]
            
            price_line = f"• **Price:** {currency_display}"
            if discount > 0:
                price_line = f"• **Price:** ~~{orig_display}~~ ➡️ **{currency_display}**"
            
            # Balance display logic
            if currency_pref == "USDT":
                disp_balance = f"${'{:.2f}'.format(balance / EXCHANGE_RATE)}"
                disp_after = f"${'{:.2f}'.format((balance - discounted_price_base) / EXCHANGE_RATE)}"
            else:
                disp_balance = f"₹{balance}"
                disp_after = f"₹{balance - discounted_price_base}"

            msg = (f"**CONFIRM PURCHASE**\n"
                   f"━━━━━━━━━━━━━━━━━━━━\n\n"
                   f"**Category:** {cat_name}\n"
                   f"**Quantity:** {qty} units\n"
                   f"{price_line}{discount_text}\n\n"
                   f"**Your Balance:** {disp_balance}\n"
                   f"**After Purchase:** {disp_after}\n\n"
                   f"━━━━━━━━━━━━━━━━━━━━\n\n"
                   f"**You will receive:**\n"
                   f"• Phone number for Telegram login\n"
                   f"• OTP code automatically detected\n"
                   f"• Account password (if applicable)\n\n"
                   f"**Important:** Please be ready to login immediately after confirmation!")

            await event.respond(msg, buttons=buttons)
            
            del shop_states[event.sender_id]
            
        except ValueError:
            await event.respond("❌ Invalid number. Enter a valid quantity (e.g. 5).")
