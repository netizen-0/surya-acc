from telethon import events, Button
from client_session import client
from database import db
from config import ADMINS, CURRENCY, EXCHANGE_RATE, SOLD_LOG_GROUP_ID, DEFAULT_ACCOUNT_PASSWORD
import asyncio
import os
import io
import json
import zipfile
import shutil
import tempfile
import re
from telethon.errors import MessageNotModifiedError
from telethon.sessions import StringSession, SQLiteSession
from utils.session import parse_session_file, update_2fa_password
from utils.log_manager import send_log


# State management for wizards (User ID -> State Dict)
admin_states = {}
TOPIC_KEY_MAP = {
    "sold": ("topic_sold_id", "Sold Accounts"),
    "stock": ("topic_stock_id", "Stock Updates"),
    "vouch": ("topic_vouch_id", "Vouches"),
    "alert": ("topic_alert_id", "Stock Alerts")
}

def format_export_item(item):
    try:
        j = json.loads(item)
        if isinstance(j, dict):
            if j.get("type") == "session":
                phone = j.get("phone", "")
                session_str = j.get("session", "")
                password = j.get("password") or DEFAULT_ACCOUNT_PASSWORD
                return f"{phone} | {session_str} | {password}"
            data = j.get("data", "")
            password = j.get("password") or DEFAULT_ACCOUNT_PASSWORD
            return f"{data} | {password}" if password else str(data)
    except Exception:
        pass
    return str(item)


def _parse_session_stock_line(raw_line: str):
    line = (raw_line or "").strip()
    if not line or "|" not in line:
        return None

    parts = [p.strip() for p in line.split("|")]
    if len(parts) < 2:
        return None

    phone = parts[0]
    session_str = parts[1]
    password = (parts[2] if len(parts) >= 3 else "").strip() or DEFAULT_ACCOUNT_PASSWORD

    phone_digits = re.sub(r"\D", "", phone or "")
    if len(phone_digits) < 6:
        return None
    if not session_str or session_str.startswith("/") or len(session_str) < 50:
        return None

    return {"type": "session", "phone": phone, "session": session_str, "password": password}

def _safe_session_filename(phone, idx):
    phone_digits = re.sub(r"\D", "", phone or "")
    base = phone_digits if phone_digits else "session"
    return f"{base}_{idx+1}.session"

def _write_session_file(session_string, file_path):
    s = StringSession(session_string)
    file_session = SQLiteSession(file_path)
    file_session.set_dc(s.dc_id, s.server_address, s.port)
    file_session.auth_key = s.auth_key
    file_session.save()
    file_session.close()

async def send_stock_log(admin_id, prod_id, items):
    if not SOLD_LOG_GROUP_ID: return
    try:
        from datetime import datetime
        user_info = await client.get_entity(admin_id)
        admin_name = f"{user_info.first_name} {user_info.last_name or ''}".strip()
        admin_mention = f"@{user_info.username}" if user_info.username else f"[{admin_id}]"
        
        prod = db.get_product(prod_id)
        prod_name = prod[2] if prod else f"ID {prod_id}"
        now = datetime.now()
        timestamp = now.strftime("%Y-%m-%d %H:%M:%S")

        lines = []
        for item in items:
            try:
                j = json.loads(item)
                if isinstance(j, dict) and j.get("type") == "session":
                    phone = j.get("phone", "Unknown")
                    session_str = j.get("session", "")
                    lines.append(f"{phone} | {session_str}")
                else:
                    lines.append(str(item))
            except Exception:
                lines.append(str(item))

        # Wrap dynamic fields in code formatting to avoid markdown parse errors (e.g. underscores in @usernames).
        header = (f"**STOCK ADDED**\n\n"
                  f"Time: `{timestamp}`\n"
                  f"Product: `{prod_name}`\n"
                  f"Admin: `{admin_mention}`\n"
                  f"Count: `{len(lines)}`\n\n")

        # Batch logs to avoid flood waits
        if len(lines) <= 3:
            content = "\n".join(lines)
            msg = header + "Items:\n" + f"```\n{content}\n```"
            await send_log(client, "stock", msg)
        else:
            content = "\n".join(lines)
            f = io.BytesIO(content.encode("utf-8"))
            f.name = f"stock_{prod_id}_{now.strftime('%Y%m%d_%H%M%S')}.txt"
            msg = header + "Items attached in file."
            await send_log(client, "stock", msg, file=f)

    except Exception as e:
        print(f"Stock Log Error: {e}")



def is_admin(user_id):
    return user_id in ADMINS

@client.on(events.NewMessage(pattern='(?i)/admin'))
async def admin_panel(event):
    if not is_admin(event.sender_id): return
    
    msg = (f"**ADMIN PANEL**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Welcome to the control center. Select an action below:")
    buttons = [
       [Button.inline("📂 + Category", b"wiz_cat_start"), Button.inline("🛒 + Product", b"wiz_prod")],
       [Button.inline("📦 + Stock", b"wiz_stock_start"), Button.inline("💰 Edit Price", b"wiz_price_start")],
       [Button.inline("🏷️ Dis. Global", b"wiz_disc_global"), Button.inline("🏷️ Dis. Category", b"wiz_disc_cat")],
       [Button.inline("🗑️ Del Stock", b"wiz_del_start"), Button.inline("❌ Del Category", b"wiz_del_cat_start")],
       [Button.inline("📤 Extract IDs", b"wiz_extract_start"), Button.inline("📢 Broadcast", b"wiz_bd")],
       [Button.inline("👥 Users", b"wiz_users_start")]
    ]
    await event.respond(msg, buttons=buttons)

# --- Category Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_cat_start"))
async def wiz_cat_start(event):
    if not is_admin(event.sender_id): return
    admin_states[event.sender_id] = {"state": "cat_name"}
    await event.respond("**📂 New Category Wizard**\n\nEnter the **Name** of the new category.")
    await event.answer()

# --- Stock Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_stock_start"))
async def wiz_stock_start(event):
    if not is_admin(event.sender_id): return
    
    # Show categories first to drill down
    cats = db.get_categories()
    if not cats:
        if hasattr(event, 'data'):
             await event.answer("No categories!", alert=True)
        else:
             await event.respond("No categories! Create one with /addcat first.")
        return

    buttons = []
    for c in cats:
        buttons.append([Button.inline(c[1], f"wiz_stock_cat_{c[0]}")])
        
    msg_text = "**📦 Add Stock Wizard**\n\nSelect the Category of the product:"
    
    if hasattr(event, 'data'):
        await event.edit(msg_text, buttons=buttons)
    else:
        await event.respond(msg_text, buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_stock_cat_(\d+)"))
async def wiz_stock_pick_prod(event):
    cat_id = int(event.data.decode().split('_')[3])
    products = db.get_active_products(cat_id, is_admin=True) # Get ALL items
    
    if not products:
        await event.answer("No products in this category!", alert=True)
        return

    buttons = []
    for p in products:
        buttons.append([Button.inline(p[2], f"wiz_stock_prod_{p[0]}")])
        
    await event.edit("**📦 Add Stock Wizard**\n\nSelect the **Product** to add stock to:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_stock_prod_(\d+)"))
async def wiz_stock_wait_file(event):
    prod_id = int(event.data.decode().split('_')[3])
    
    admin_states[event.sender_id] = {
        "state": "waiting_stock_file",
        "prod_id": prod_id
    }
    
    await event.respond(
        f"**📦 Adding Stock for Product ID {prod_id}**\n\n"
        f"👉 **Send the file (.txt) OR text message now.**\n"
        f"_(Each line will be one item)_\n\n"
        f"Session line format:\n"
        f"`+919999999999 | <session_string> | <password optional>`\n\n"
        f"Type /cancel to abort."
    )
    await event.answer()

# --- Extract Stock Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_extract_start"))
async def wiz_extract_start(event):
    if not is_admin(event.sender_id): return
    
    cats = db.get_categories()
    if not cats:
        await event.answer("No categories!", alert=True)
        return

    buttons = []
    for c in cats:
        buttons.append([Button.inline(c[1], f"wiz_extract_cat_{c[0]}")])
        
    msg_text = "**📤 Extract Stock**\n\nSelect the Category:"
    if hasattr(event, 'data'):
        await event.edit(msg_text, buttons=buttons)
    else:
        await event.respond(msg_text, buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_extract_cat_(\d+)"))
async def wiz_extract_pick_prod(event):
    cat_id = int(event.data.decode().split('_')[3])
    products = db.get_active_products(cat_id, is_admin=True)
    
    if not products:
        await event.answer("No products in this category!", alert=True)
        return

    buttons = []
    for p in products:
        stock_count = db.get_stock_count(p[0])
        buttons.append([Button.inline(f"{p[2]} ({stock_count} in stock)", f"wiz_extract_prod_{p[0]}")])
        
    await event.edit("**📤 Extract Stock**\n\nSelect the Product to extract:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_extract_prod_(\d+)"))
async def wiz_extract_qty(event):
    prod_id = int(event.data.decode().split('_')[3])
    admin_states[event.sender_id] = {
        "state": "waiting_extract_qty",
        "prod_id": prod_id
    }
    await event.respond(
        f"**📤 Extract Stock for Product ID {prod_id}**\n\n"
        f"Send the **quantity** to extract, or type `all` to export everything."
    )
    await event.answer()

@client.on(events.NewMessage(pattern='(?i)/extractstock'))
async def extract_stock_cmd(event):
    if not is_admin(event.sender_id): return
    await wiz_extract_start(event)

# --- Broadcast Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_bd"))
async def wiz_bd_start(event):
    if not is_admin(event.sender_id): return
    
    admin_states[event.sender_id] = {"state": "waiting_broadcast"}
    await event.respond("**📢 Broadcast Mode**\n\nSend the message you want to broadcast to all users (Text, Photo, etc).")
    await event.answer()

# --- Product Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_prod"))
async def wiz_prod_start(event):
    if not is_admin(event.sender_id): return
    
    # Step 1: Ask for Name
    admin_states[event.sender_id] = {"state": "prod_name"}
    await event.respond("**🛒 New Product Wizard**\n\nStep 1/4: Enter **Product Name**.")
    await event.answer()

# --- Global Message Handler for Wizards ---
@client.on(events.NewMessage())
async def wizard_handler(event):
    if not is_admin(event.sender_id): return
    if event.sender_id not in admin_states: return

    raw_text = (event.raw_text or "").strip()
    first_token = raw_text.split(maxsplit=1)[0] if raw_text else ""
    cmd = ""
    if first_token.startswith("/"):
        cmd = first_token.split("@", 1)[0].lower()

    # Never swallow /start; admins use it to recover from wizard states.
    if cmd == "/start":
        try:
            del admin_states[event.sender_id]
        except Exception:
            pass
        return

    # Debug command is handled elsewhere; let it propagate.
    if cmd == "/build":
        return
    
    if hasattr(event, "stop_propagation"):
        try:
            event.stop_propagation()
        except Exception:
            pass
    
    state_data = admin_states[event.sender_id]
    state = state_data.get("state")

    if cmd == "/cancel":
        del admin_states[event.sender_id]
        await event.respond("✅ Cancelled.", buttons=[[Button.inline("🔙 Admin Panel", b"admin_back")]])
        return
    
    if state == "waiting_manage_id":
        try:
            target_uid = int(event.text.strip())
            user = db.get_user(target_uid)
            if not user:
                await event.respond(f"❌ User `{target_uid}` not found. Try again or exit with /cancel")
                return
            del admin_states[event.sender_id]
            await wiz_user_manage_menu(event, target_uid)
        except ValueError:
            await event.respond("❌ Invalid User ID. Please enter a number.")
        return

    if state == "waiting_set_bal":
        try:
            target_uid = state_data["target_uid"]
            amount = float(event.text.strip())
            db.set_balance(target_uid, amount)
            await event.respond(f"✅ Balance for `{target_uid}` set to **{CURRENCY}{amount:.2f}**")
            del admin_states[event.sender_id]
            await wiz_user_manage_menu(event, target_uid)
        except ValueError:
            await event.respond("❌ Invalid amount. Please enter a number.")
        return

    if state == "waiting_extract_qty":
        try:
            text = (event.text or "").strip().lower()
            prod_id = state_data["prod_id"]
            limit = None
            if text not in ("all", "*"):
                qty = int(text)
                if qty < 1:
                    raise ValueError
                limit = qty

            items = db.consume_unsold_stock_bulk(prod_id, limit=limit)
            if not items:
                await event.respond("❌ No stock available to extract.")
                del admin_states[event.sender_id]
                return

            # New export: deliver .session files (ZIP) instead of session strings
            session_items = []
            other_items = []
            for item in items:
                try:
                    j = json.loads(item)
                except Exception:
                    other_items.append(item)
                    continue
                if isinstance(j, dict) and j.get("type") == "session" and j.get("session"):
                    session_items.append(j)
                else:
                    other_items.append(item)

            if session_items:
                temp_dir = tempfile.mkdtemp(prefix=f"extract_{prod_id}_")
                zip_path = None
                password_lines = []
                error_lines = []
                written_count = 0
                try:
                    for idx, j in enumerate(session_items):
                        phone = j.get("phone", "")
                        session_str = j.get("session", "")
                        if not session_str:
                            error_lines.append(f"{phone} | missing session")
                            continue
                        filename = _safe_session_filename(phone, idx)
                        out_path = os.path.join(temp_dir, filename)
                        try:
                            _write_session_file(session_str, out_path)
                            written_count += 1
                        except Exception as e:
                            error_lines.append(f"{phone} | {e}")
                            continue

                        password = j.get("password") or DEFAULT_ACCOUNT_PASSWORD
                        if password:
                            password_lines.append(f"{phone} | {password}")

                    if password_lines:
                        with open(os.path.join(temp_dir, "passwords.txt"), "w", encoding="utf-8") as pf:
                            pf.write("\n".join(password_lines))
                    if other_items:
                        with open(os.path.join(temp_dir, "other_items.txt"), "w", encoding="utf-8") as of:
                            of.write("\n".join([str(x) for x in other_items]))
                    if error_lines:
                        with open(os.path.join(temp_dir, "errors.txt"), "w", encoding="utf-8") as ef:
                            ef.write("\n".join(error_lines))

                    zip_base = os.path.join(tempfile.gettempdir(), f"extract_{prod_id}_{event.sender_id}_{event.id}")
                    zip_path = shutil.make_archive(zip_base, "zip", temp_dir)

                    msg_lines = [
                        f"Extracted {written_count} session(s) from Product ID {prod_id}.",
                        "Items are marked as sold to prevent re-sale."
                    ]
                    if error_lines:
                        msg_lines.append(f"Skipped {len(error_lines)} invalid session(s).")
                    if other_items:
                        msg_lines.append(f"Non-session items: {len(other_items)} (see other_items.txt).")

                    await event.respond("\n".join(msg_lines))
                    await client.send_file(event.chat_id, zip_path, caption="Extracted session files (ZIP).")
                finally:
                    try:
                        shutil.rmtree(temp_dir, ignore_errors=True)
                    except Exception:
                        pass
                    if zip_path and os.path.exists(zip_path):
                        try:
                            os.remove(zip_path)
                        except Exception:
                            pass
            else:
                lines = [format_export_item(item) for item in items]
                content = "\n".join(lines)
                f = io.BytesIO(content.encode("utf-8"))
                f.name = f"extract_{prod_id}_{len(items)}.txt"
                
                await event.respond(
                    f"Extracted {len(items)} items from Product ID {prod_id}.\n"
                    "These items are marked as sold to prevent re-sale."
                )
                await client.send_file(event.chat_id, f, caption="Extracted stock file.")
            
            del admin_states[event.sender_id]
            try:
                await send_log(
                    client,
                    "stock",
                    f"STOCK EXTRACTED\n\n"
                    f"Admin: `{event.sender_id}`\n"
                    f"Product ID: `{prod_id}`\n"
                    f"Count: `{len(items)}`"
                )
            except Exception:
                pass
            return

            lines = [format_export_item(item) for item in items]
            content = "\n".join(lines)
            f = io.BytesIO(content.encode("utf-8"))
            f.name = f"extract_{prod_id}_{len(items)}.txt"
            
            await event.respond(
                f"✅ Extracted **{len(items)}** items from Product ID {prod_id}.\n"
                f"These items are marked as **sold** to prevent re-sale."
            )
            await client.send_file(event.chat_id, f, caption="📦 Extracted stock file.")
            
            try:
                await send_log(
                    client,
                    "stock",
                    f"📤 **STOCK EXTRACTED**\n\n"
                    f"👤 Admin: `{event.sender_id}`\n"
                    f"📦 Product ID: `{prod_id}`\n"
                    f"🔢 Count: `{len(items)}`"
                )
            except Exception:
                pass

            del admin_states[event.sender_id]
        except ValueError:
            await event.respond("❌ Invalid quantity. Send a number (e.g. 10) or `all`.")
        return
    
    if state == "waiting_broadcast":
        # Broadcast logic
        users = db.get_user_ids() # Need to add this method to DB
        count = 0
        status_msg = await event.respond(f"🚀 Broadcasting to users...")
        
        for uid in users:
            try:
                await client.send_message(uid, event.message)
                count += 1
            except Exception:
                pass # Blocked/Deleted
        
        await status_msg.edit(f"✅ Broadcast complete sent to {count} users.")
        del admin_states[event.sender_id]
        return

    # Category Wizard
    if state == "cat_name":
        db.add_category(event.text)
        await event.respond(f"✅ Category **{event.text}** Created!")
        del admin_states[event.sender_id]
        return

    # Stock Wizard
    if state == "waiting_stock_file":
        prod_id = state_data["prod_id"]
        count = 0
        
        if cmd:
            await event.respond(
                "⚠️ You're currently in **Add Stock** mode.\n\n"
                "Send the stock file/text, or type /cancel to exit."
            )
            return
        
        # File logic
        if event.file and event.file.name:
             path = await event.download_media()
             
             if event.file.name.endswith('.session'):
                 # Handle Session File
                 msg = await event.respond("⚙️ Processing Session File...")
                 s_str, phone, valid, has_2fa, hint = await parse_session_file(path)
                 
                 if valid:
                     data_obj = {
                         "type": "session",
                         "phone": phone,
                         "session": s_str
                     }

                     if has_2fa:
                         admin_states[event.sender_id] = {
                             "state": "waiting_session_2fa_pass",
                             "prod_id": prod_id,
                             "pending_sessions": [data_obj],
                             "count": 1
                         }
                         hint_text = f"\nHint: `{hint}`" if hint else ""
                         await msg.edit(
                             f"🔐 **2FA Detected** for `{phone}`.{hint_text}\n\n"
                             f"Send the **old 2FA password** now.\n"
                             f"Password will be changed to `{DEFAULT_ACCOUNT_PASSWORD}`."
                         )
                         os.remove(path)
                         return

                     set_ok, set_err = await update_2fa_password(
                         s_str,
                         None,
                         DEFAULT_ACCOUNT_PASSWORD
                     )
                     if not set_ok:
                         await msg.edit(f"Failed to set 2FA for `{phone}`: {set_err}")
                         os.remove(path)
                         return

                     data_obj["password"] = DEFAULT_ACCOUNT_PASSWORD
                     # Store JSON string as the 'data'
                     json_str = json.dumps(data_obj)
                     db.add_stock(prod_id, json_str)
                     count += 1
                     await msg.edit(f"✅ Parsed & Added Session: {phone} (2FA set)")
                     await send_stock_log(event.sender_id, prod_id, [json_str])
                     del admin_states[event.sender_id]
                 else:
                     await msg.edit("❌ Invalid or corrupted session file.")
                 
                 os.remove(path)
                 
             elif event.file.name.endswith('.txt'):
                 # Handle Text File (force BRAHMAN password)
                 data_list = []
                 with open(path, 'r', encoding='utf-8') as f:
                     for line in f:
                         line = line.strip()
                         if line:
                             data_list.append(line)

                 os.remove(path)

                 if data_list:
                     added_items_list = []
                     for item in data_list:
                         session_obj = _parse_session_stock_line(item)
                         if session_obj:
                             final_data = json.dumps(session_obj)
                         else:
                             try:
                                 item_json = json.loads(item)
                                 if isinstance(item_json, dict):
                                     item_json["password"] = DEFAULT_ACCOUNT_PASSWORD
                                     final_data = json.dumps(item_json)
                                 else:
                                     final_data = json.dumps({"data": item, "password": DEFAULT_ACCOUNT_PASSWORD})
                             except Exception:
                                 final_data = json.dumps({"data": item, "password": DEFAULT_ACCOUNT_PASSWORD})

                         db.add_stock(prod_id, final_data)
                         added_items_list.append(final_data)
                         count += 1

                     if added_items_list:
                         await send_stock_log(event.sender_id, prod_id, added_items_list)

                     await event.respond(
                         f"✅ Added **{len(added_items_list)}** items to Product ID {prod_id} "
                         f"(Password set to `{DEFAULT_ACCOUNT_PASSWORD}`)."
                     )
                     del admin_states[event.sender_id]
                 else:
                     await event.respond("❌ No valid items found in the file.")
                 return

             elif event.file.name.endswith('.zip'):
                 # Handle ZIP File
                 msg = await event.respond("⚙️ Processing ZIP File...")
                 path = await event.download_media()
                 extract_dir = f"temp_zip_{event.sender_id}_{event.id}"
                 os.makedirs(extract_dir, exist_ok=True)
                 
                 added_count = 0
                 pending_2fa = []
                 pending_hints = []
                 failed_set = []
                 invalid_count = 0
                 try:
                     with zipfile.ZipFile(path, 'r') as zip_ref:
                         zip_ref.extractall(extract_dir)
                     
                     # Process extracted files
                     added_zip_items = []
                     for root, dirs, files in os.walk(extract_dir):
                         for file in files:
                             if file.endswith('.session'):
                                 full_path = os.path.join(root, file)
                                 try:
                                     s_str, phone, valid, has_2fa, hint = await parse_session_file(full_path)
                                     
                                     if valid:
                                         data_obj = {
                                             "type": "session",
                                             "phone": phone,
                                             "session": s_str
                                         }
                                         if has_2fa:
                                             pending_2fa.append(data_obj)
                                             if hint:
                                                 pending_hints.append(hint)
                                         else:
                                             set_ok, set_err = await update_2fa_password(
                                                 s_str,
                                                 None,
                                                 DEFAULT_ACCOUNT_PASSWORD
                                             )
                                             if not set_ok:
                                                 failed_set.append(f"{phone} | {set_err}")
                                                 continue
                                             data_obj["password"] = DEFAULT_ACCOUNT_PASSWORD
                                             json_item = json.dumps(data_obj)
                                             db.add_stock(prod_id, json_item)
                                             added_zip_items.append(json_item)
                                             added_count += 1

                                             if added_count % 5 == 0:
                                                 await msg.edit(f"Parsed {added_count} sessions...")
                                     else:
                                         invalid_count += 1
                                         continue
                                 except Exception as e:
                                     print(f"Error processing session inside zip: {e}")
                     if added_zip_items:
                         await send_stock_log(event.sender_id, prod_id, added_zip_items)

                     fail_text = ""
                     if failed_set:
                         details = "\n".join([f"- {item}" for item in failed_set[:3]])
                         more = "" if len(failed_set) <= 3 else f"\n...and {len(failed_set) - 3} more"
                         fail_text = (
                             f"\nFailed to set 2FA for {len(failed_set)} session(s). Not added.\n"
                             f"{details}{more}"
                         )
                         try:
                             await send_log(client, "alert",
                                            f"2FA set failed for {len(failed_set)} session(s) in ZIP upload.")
                         except Exception:
                             pass
                     if invalid_count:
                         fail_text += f"\nSkipped {invalid_count} invalid/corrupt session(s)."

                     if pending_2fa:
                         admin_states[event.sender_id] = {
                             "state": "waiting_session_2fa_pass",
                             "prod_id": prod_id,
                             "pending_sessions": pending_2fa,
                             "count": len(pending_2fa)
                         }
                         hint_text = ""
                         if pending_hints:
                             uniq_hints = list(dict.fromkeys(pending_hints))[:3]
                             hint_text = f"\nHints: `{', '.join(uniq_hints)}`"
                         await msg.edit(
                             f"Added **{added_count}** sessions from ZIP.\n"
                             f"Note: **{len(pending_2fa)} sessions have 2FA enabled.**{hint_text}\n\n"
                             f"Send the **old 2FA password** now.\n"
                             f"Password will be changed to `{DEFAULT_ACCOUNT_PASSWORD}`.{fail_text}"
                         )
                         return

                     await msg.edit(f"Extracted & Added **{added_count}** sessions from ZIP!{fail_text}")
                     del admin_states[event.sender_id]
                     return
                     
                 except Exception as e:
                     await msg.edit(f"❌ Error processing ZIP: {str(e)}")
                 finally:
                     if os.path.exists(extract_dir):
                         shutil.rmtree(extract_dir)
                     if os.path.exists(path):
                         os.remove(path)
                 
                 # Return here to avoid double response below
                 del admin_states[event.sender_id]
                 return
                 
             else:
                  await event.respond("❌ Unsupported file type. Send .txt, .session or .zip")
                  return
        elif event.text:
            # Treat message as one item or multiple lines?
            # Let's assume valid text lines
            lines = event.text.split('\n')
            data_list = []
            for line in lines:
                if line.strip():
                    data_list.append(line.strip())

            if data_list:
                added_items_list = []
                for item in data_list:
                    session_obj = _parse_session_stock_line(item)
                    if session_obj:
                        final_data = json.dumps(session_obj)
                        db.add_stock(prod_id, final_data)
                        added_items_list.append(final_data)
                        count += 1
                        continue
                    try:
                        item_json = json.loads(item)
                        if isinstance(item_json, dict):
                            item_json["password"] = DEFAULT_ACCOUNT_PASSWORD
                            final_data = json.dumps(item_json)
                        else:
                            final_data = json.dumps({"data": item, "password": DEFAULT_ACCOUNT_PASSWORD})
                    except Exception:
                        final_data = json.dumps({"data": item, "password": DEFAULT_ACCOUNT_PASSWORD})

                    db.add_stock(prod_id, final_data)
                    added_items_list.append(final_data)
                    count += 1

                if added_items_list:
                    await send_stock_log(event.sender_id, prod_id, added_items_list)

                await event.respond(
                    f"✅ Added **{len(added_items_list)}** items to Product ID {prod_id} "
                    f"(Password set to `{DEFAULT_ACCOUNT_PASSWORD}`)."
                )
                del admin_states[event.sender_id]
            else:
                await event.respond("❌ No valid items found.")
            return

    # Stock Wizard: Password Step
    if state == "waiting_stock_pass":
        password = (event.text or "").strip()
        if not password or password == "/skip":
            password = DEFAULT_ACCOUNT_PASSWORD
        
        items = state_data["items"]
        prod_id = state_data["prod_id"]
        count = 0
        added_log_items = []
        
        for item in items:
            # If we have a password, we should store as JSON to keep structure
            if password:
                # If item is already JSON (session), parse it
                try:
                    item_json = json.loads(item)
                    if isinstance(item_json, dict):
                        item_json["password"] = password
                        final_data = json.dumps(item_json)
                    else:
                        # Should not happen if just text
                        final_data = json.dumps({"data": item, "password": password})
                except:
                    # Plain text item
                    final_data = json.dumps({"data": item, "password": password})
            else:
                # No password, store as is (or json if consistent? Let's keep as is for backward compat unless forced)
                # Actually, to be consistent, if we want to show password later, we need to know.
                # But existing code adds raw string. Let's keep raw string if no password.
                final_data = item
                
            db.add_stock(prod_id, final_data)
            added_log_items.append(final_data)
            count += 1
            
        await event.respond(f"✅ Added **{count}** items to Product ID {prod_id}!" + (f" (Password: `{password}`)" if password else ""))
        
        if added_log_items:
            await send_stock_log(event.sender_id, prod_id, added_log_items)
            
        del admin_states[event.sender_id]
        return

    # Stock Wizard: 2FA Password Step (Session Uploads)
    if state == "waiting_session_2fa_pass":
        old_password = (event.text or "").strip()
        if not old_password:
            await event.respond("❌ Please send the **old 2FA password** (text only).")
            return
        
        prod_id = state_data.get("prod_id")
        pending_sessions = state_data.get("pending_sessions", [])
        added_log_items = []
        
        failed_sessions = []
        for data_obj in pending_sessions:
            session_str = data_obj.get("session")
            phone = data_obj.get("phone", "Unknown")
            if not session_str:
                failed_sessions.append((data_obj, "missing session"))
                continue
            set_ok, set_err = await update_2fa_password(
                session_str,
                old_password,
                DEFAULT_ACCOUNT_PASSWORD
            )
            if not set_ok:
                failed_sessions.append((data_obj, set_err))
                continue
            data_obj["password"] = DEFAULT_ACCOUNT_PASSWORD
            json_item = json.dumps(data_obj)
            db.add_stock(prod_id, json_item)
            added_log_items.append(json_item)

        msg = (f"Added **{len(added_log_items)}** sessions to Product ID {prod_id}!"
                 + f" (Password set to `{DEFAULT_ACCOUNT_PASSWORD}`)")
        if failed_sessions:
            details = "\n".join([f"- {s.get('phone', 'Unknown')}: {err}" for s, err in failed_sessions[:3]])
            more = "" if len(failed_sessions) <= 3 else f"\n...and {len(failed_sessions) - 3} more"
            msg += (
                f"\nFailed to update {len(failed_sessions)} session(s). Not added.\n"
                f"{details}{more}"
            )
        await event.respond(msg)

        if added_log_items:
            await send_stock_log(event.sender_id, prod_id, added_log_items)

        if failed_sessions:
            admin_states[event.sender_id] = {
                "state": "waiting_session_2fa_pass",
                "prod_id": prod_id,
                "pending_sessions": [s for s, _ in failed_sessions],
                "count": len(failed_sessions)
            }
            await event.respond("Send the old 2FA password again for the failed sessions, or /cancel.")
            try:
                await send_log(client, "alert",
                               f"2FA update failed for {len(failed_sessions)} session(s) (old password may be wrong).")
            except Exception:
                pass
        else:
            del admin_states[event.sender_id]
        return

    # Delete Stock Wizard
    if state == "del_confirm":
        return

    # Product Price Edit Wizard
    if state == "price_edit_val":
        try:
            prod_id = state_data["prod_id"]
            new_price = float(event.text)
            db.update_price(prod_id, new_price)
            await event.respond(f"✅ Price for Product ID {prod_id} updated to **{CURRENCY}{new_price}**")
            del admin_states[event.sender_id]
        except ValueError:
            await event.respond("❌ Invalid number. Please enter a valid price (e.g. 10 or 10.5)")
        return

    # Global Discount
    if state == "global_disc_val":
        try:
            val = float(event.text)
            if val < 0 or val > 100: raise ValueError
            db.set_config("global_discount", val)
            await event.respond(f"✅ **Global Discount Set to {val}%**")
            del admin_states[event.sender_id]
        except ValueError:
            await event.respond("❌ Invalid percent (0-100).")
        return

    # Category Discount
    if state == "cat_disc_val":
        try:
            val = float(event.text)
            if val < 0 or val > 100: raise ValueError
            cat_id = state_data["cat_id"]
            db.set_category_discount(cat_id, val)
            await event.respond(f"✅ **Category Discount Set to {val}%**")
            del admin_states[event.sender_id]
        except ValueError:
            await event.respond("❌ Invalid percent (0-100).")
        return

    # Product Wizard Steps
    if state == "prod_name":
        state_data["name"] = event.text
        # Skip Description, set default
        state_data["desc"] = "High Quality Account"
        state_data["state"] = "prod_price"
        await event.respond(f"Step 2/3: Enter **Price in {CURRENCY}**.")
        return

    if state == "prod_price":
        try:
            price = float(event.text)
            state_data["price"] = price
            
            # Show Categories to pick
            cats = db.get_categories()
            if not cats:
                await event.respond("❌ No categories found! Create one with `/addcat` first.")
                del admin_states[event.sender_id]
                return
                
            buttons = []
            for c in cats:
                buttons.append([Button.inline(c[1], f"wiz_pick_cat_{c[0]}")])
            
            state_data["state"] = "prod_cat"
            await event.respond("Step 3/3: Select **Category**.", buttons=buttons)
            
        except ValueError:
            await event.respond("❌ Invalid number. Try again.")
        return

@client.on(events.CallbackQuery(pattern=r"wiz_pick_cat_(\d+)"))
async def wiz_finish(event):
    if event.sender_id not in admin_states: return
    
    cat_id = int(event.data.decode().split('_')[3])
    data = admin_states[event.sender_id]
    
    db.add_product(cat_id, data["name"], data["desc"], data["price"])
    
    await event.edit(f"✅ **Product Created!**\n\nName: {data['name']}\nPrice: {data['price']}")
    del admin_states[event.sender_id]

# Keep old commands too
# --- User Management Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_users_start"))
async def wiz_users_start(event):
    if not is_admin(event.sender_id): return
    
    stats = db.get_user_stats()
    msg = (f"**👥 USER MANAGEMENT**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Total Registered Users: **{stats['total_users']}**\n"
           f"Total Combined Balance: **{CURRENCY}{stats['total_balance']:.2f}**\n\n"
           f"Select an action below:")
           
    buttons = [
        [Button.inline("📊 View All Users", b"wiz_users_all")],
        [Button.inline("🔍 Manage Specific User", b"wiz_users_manage")],
        [Button.inline("⚠️ Reset All Balances", b"wiz_users_clear_conf")],
        [Button.inline("🔙 Back", b"admin_back")]
    ]
    if hasattr(event, 'data'):
        await event.edit(msg, buttons=buttons)
    else:
        await event.respond(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=b"wiz_users_all"))
async def wiz_users_all(event):
    if not is_admin(event.sender_id): return
    
    users = db.get_all_user_balances()
    if not users:
        await event.answer("No users registered yet!", alert=True)
        return
        
    msg = "**📊 ALL USER BALANCES**\n━━━━━━━━━━━━━━━━━━━━\n\n"
    # Show last 20 users to avoid message limit
    for u in users[-20:]:
        uid, uname, full_name, bal = u
        name = full_name or uname or f"User {uid}"
        msg += f"`{uid}` | {name} | **{CURRENCY}{bal:.2f}**\n"
        
    if len(users) > 20:
        msg += f"\n_...and {len(users)-20} more users._"
        
    await event.edit(msg, buttons=[[Button.inline("🔙 Back", b"wiz_users_start")]])

@client.on(events.CallbackQuery(pattern=b"wiz_users_clear_conf"))
async def wiz_users_clear_confirm(event):
    if not is_admin(event.sender_id): return
    
    msg = (f"**⚠️ DANGER ZONE**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Are you sure you want to **RESET ALL USER BALANCES TO 0**?\n"
           f"This action cannot be undone.")
           
    buttons = [
        [Button.inline("✅ Yes, Reset Everyone", b"wiz_users_clear_do")],
        [Button.inline("❌ Cancel", b"wiz_users_start")]
    ]
    await event.edit(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=b"wiz_users_clear_do"))
async def wiz_users_clear_do(event):
    if not is_admin(event.sender_id): return
    
    db.clear_all_user_balances()
    await event.edit("✅ **All user balances have been reset to 0.**", buttons=[[Button.inline("🔙 Back", b"wiz_users_start")]])

@client.on(events.CallbackQuery(pattern=b"wiz_users_manage"))
async def wiz_manage_user_start(event):
    if not is_admin(event.sender_id): return
    
    admin_states[event.sender_id] = {"state": "waiting_manage_id"}
    await event.respond("**🔍 User Search**\n\nEnter the **User ID** you want to manage.")
    await event.answer()

async def wiz_user_manage_menu(event, target_uid):
    user = db.get_user(target_uid)
    if not user:
        await event.respond(f"❌ User `{target_uid}` not found.")
        return
        
    # user index 3 is balance
    # index 5 is is_authorized
    bal = user[3]
    full_name = user[2]
    is_auth = user[5]
    
    auth_text = "✅ Authorized" if is_auth else "❌ Not Authorized"
    
    msg = (f"**👤 MANAGE USER**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"**Name:** {full_name}\n"
           f"**User ID:** `{target_uid}`\n"
           f"**Balance:** **{CURRENCY}{bal:.2f}**\n"
           f"**Status:** {auth_text}\n\n"
           f"Select an action:")
           
    buttons = [
        [Button.inline("💰 Set Balance", f"wiz_ubal_set_{target_uid}"), Button.inline("🗑️ Reset to 0", f"wiz_ubal_zero_{target_uid}")],
        [Button.inline("🔐 Toggle Auth", f"wiz_uauth_toggle_{target_uid}")],
        [Button.inline("🔙 Back", b"wiz_users_start")]
    ]
    
    if hasattr(event, 'data'):
        try:
            await event.edit(msg, buttons=buttons)
        except MessageNotModifiedError:
            pass
    else:
        await event.respond(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_ubal_set_(\d+)"))
async def wiz_user_set_bal_start(event):
    if not is_admin(event.sender_id): return
    uid = int(event.data.decode().split('_')[3])
    admin_states[event.sender_id] = {"state": "waiting_set_bal", "target_uid": uid}
    await event.respond(f"**💰 Set Balance for `{uid}`**\n\nEnter the new **Balance amount** (Number only):")
    await event.answer()

@client.on(events.CallbackQuery(pattern=r"wiz_ubal_zero_(\d+)"))
async def wiz_user_reset_bal_do(event):
    if not is_admin(event.sender_id): return
    uid = int(event.data.decode().split('_')[3])
    db.set_balance(uid, 0.0)
    await event.answer(f"Balance reset to 0 for {uid}")
    await wiz_user_manage_menu(event, uid)

@client.on(events.CallbackQuery(pattern=r"wiz_uauth_toggle_(\d+)"))
async def wiz_user_toggle_auth(event):
    if not is_admin(event.sender_id): return
    uid = int(event.data.decode().split('_')[3])
    user = db.get_user(uid)
    if user:
        new_status = not user[5]
        db.set_authorized(uid, new_status)
        await event.answer(f"Auth set to {new_status} for {uid}")
        await wiz_user_manage_menu(event, uid)

@client.on(events.NewMessage(pattern='(?i)/addcat'))
async def add_cat_cmd(event):
    if not is_admin(event.sender_id): return
    try:
        name = event.text.split(" ", 1)[1]
        db.add_category(name)
        await event.respond(f"✅ Category **{name}** added!")
    except IndexError: pass

@client.on(events.NewMessage(pattern='(?i)/authorize'))
async def authorize_user(event):
    if not is_admin(event.sender_id): return
    try:
        user_id = int(event.text.split(" ")[1])
        db.set_authorized(user_id, True)
        await event.respond(f"✅ User `{user_id}` is now **Authorized** (Unlimited Shopping).")
    except Exception:
        await event.respond("Usage: `/authorize [user_id]`")

@client.on(events.NewMessage(pattern='(?i)/unauthorize'))
async def unauthorize_user(event):
    if not is_admin(event.sender_id): return
    try:
        user_id = int(event.text.split(" ")[1])
        db.set_authorized(user_id, False)
        await event.respond(f"❌ User `{user_id}` is now **Unauthorized**.")
    except Exception:
        await event.respond("Usage: `/unauthorize [user_id]`")

@client.on(events.NewMessage(pattern='(?i)/addstock'))
async def add_stock_handler(event):
    if not is_admin(event.sender_id): return
    # Redirect to wizard
    await wiz_stock_start(event)

@client.on(events.NewMessage(pattern='(?i)/setqr'))
async def set_qr_cmd(event):
    if not is_admin(event.sender_id): return
    # Check if reply has media
    reply = await event.get_reply_message()
    if reply and reply.photo:
        await reply.download_media("qr_code.jpg")
        await event.respond("✅ **payment QR Code Set!**\nUsers will now see this image when paying via UPI.")
    else:
        await event.respond("❌ **Usage:** Reply to a photo with `/setqr` to set it as the payment QR code.")

@client.on(events.NewMessage(pattern='(?i)/qrbep20'))
async def set_qr_bep20(event):
    if not is_admin(event.sender_id): return
    reply = await event.get_reply_message()
    if reply and reply.photo:
        await reply.download_media("qr_bep20.jpg")
        await event.respond("✅ **BEP20 QR Set!**")
    else:
        await event.respond("❌ Usage: Reply to photo with `/qrbep20`")

@client.on(events.NewMessage(pattern='(?i)/qrpoly'))
async def set_qr_poly(event):
    if not is_admin(event.sender_id): return
    reply = await event.get_reply_message()
    if reply and reply.photo:
        await reply.download_media("qr_poly.jpg")
        await event.respond("✅ **Polygon QR Set!**")
    else:
        await event.respond("❌ Usage: Reply to photo with `/qrpoly`")

@client.on(events.NewMessage(pattern='(?i)/qrtrc20'))
async def set_qr_trc20(event):
    if not is_admin(event.sender_id): return
    reply = await event.get_reply_message()
    if reply and reply.photo:
        await reply.download_media("qr_trc20.jpg")
        await event.respond("✅ **TRC20 QR Set!**")
    else:
        await event.respond("❌ Usage: Reply to photo with `/qrtrc20`")

@client.on(events.NewMessage(pattern='(?i)/qrton'))
async def set_qr_ton(event):
    if not is_admin(event.sender_id): return
    reply = await event.get_reply_message()
    if reply and reply.photo:
        await reply.download_media("qr_ton.jpg")
        await event.respond("✅ **TON QR Set!**")
    else:
        await event.respond("❌ Usage: Reply to photo with `/qrton`")

def _get_cmd_arg(raw_text):
    parts = (raw_text or "").strip().split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""

@client.on(events.NewMessage(pattern='(?i)/setupi'))
async def set_upi_id(event):
    if not is_admin(event.sender_id): return
    upi = _get_cmd_arg(event.raw_text)
    if not upi:
        await event.respond("❌ Usage: `/setupi yourupi@upi`")
        return
    db.set_config("pay_upi", upi)
    await event.respond(f"✅ UPI ID updated to: `{upi}`")

@client.on(events.NewMessage(pattern='(?i)/settrc20'))
async def set_usdt_trc20(event):
    if not is_admin(event.sender_id): return
    addr = _get_cmd_arg(event.raw_text)
    if not addr:
        await event.respond("❌ Usage: `/settrc20 TRC20_ADDRESS`")
        return
    db.set_config("pay_usdt_trc20", addr)
    await event.respond(f"✅ TRC20 address updated to:\n`{addr}`")

@client.on(events.NewMessage(pattern='(?i)/setbep20'))
async def set_usdt_bep20(event):
    if not is_admin(event.sender_id): return
    addr = _get_cmd_arg(event.raw_text)
    if not addr:
        await event.respond("❌ Usage: `/setbep20 BEP20_ADDRESS`")
        return
    db.set_config("pay_usdt_bep20", addr)
    await event.respond(f"✅ BEP20 address updated to:\n`{addr}`")

@client.on(events.NewMessage(pattern='(?i)/setpoly'))
async def set_usdt_polygon(event):
    if not is_admin(event.sender_id): return
    addr = _get_cmd_arg(event.raw_text)
    if not addr:
        await event.respond("❌ Usage: `/setpoly POLYGON_ADDRESS`")
        return
    db.set_config("pay_usdt_polygon", addr)
    await event.respond(f"✅ Polygon address updated to:\n`{addr}`")

@client.on(events.NewMessage(pattern='(?i)/setton'))
async def set_ton_address(event):
    if not is_admin(event.sender_id): return
    addr = _get_cmd_arg(event.raw_text)
    if not addr:
        await event.respond("❌ Usage: `/setton TON_ADDRESS`")
        return
    db.set_config("pay_ton_address", addr)
    await event.respond(f"✅ TON address updated to:\n`{addr}`")

@client.on(events.NewMessage(pattern='(?i)/settonmemo'))
async def set_ton_memo(event):
    if not is_admin(event.sender_id): return
    memo = _get_cmd_arg(event.raw_text)
    if not memo:
        await event.respond("❌ Usage: `/settonmemo 1438321`")
        return
    db.set_config("pay_ton_memo", memo)
    await event.respond(f"✅ TON memo/tag updated to: `{memo}`")

@client.on(events.NewMessage(pattern='(?i)/payconfig'))
async def show_pay_config(event):
    if not is_admin(event.sender_id): return
    upi = db.get_config("pay_upi") or "Not set"
    poly = db.get_config("pay_usdt_polygon") or "Not set"
    trc = db.get_config("pay_usdt_trc20") or "Not set"
    bep = db.get_config("pay_usdt_bep20") or "Not set"
    ton = db.get_config("pay_ton_address") or "Not set"
    ton_memo = db.get_config("pay_ton_memo") or "Not set"
    msg = (
        "**PAYMENT CONFIG (DB)**\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"**UPI:** `{upi}`\n\n"
        f"**USDT Polygon:**\n`{poly}`\n\n"
        f"**USDT TRC20:**\n`{trc}`\n\n"
        f"**USDT BEP20:**\n`{bep}`\n\n"
        f"**TON Address:**\n`{ton}`\n"
        f"**TON Memo/Tag:** `{ton_memo}`"
    )
    await event.respond(msg)

@client.on(events.NewMessage(pattern='(?i)/addbalance'))
async def add_balance_currency(event):
    if not is_admin(event.sender_id): return
    # Usage: /addbalance [amount] [user_id]
    # Examples: /addbalance 100 12345 (INR)
    #           /addbalance $10 12345 (USDT)
    try:
        parts = event.text.split(" ")
        amount_str = parts[1]
        user_id = int(parts[2])
        
        if amount_str.startswith("$"):
            # USDT -> Convert to INR
            usdt_val = float(amount_str.replace("$", ""))
            amount_inr = usdt_val * EXCHANGE_RATE
            currency_type = "USDT"
        else:
            # INR
            amount_inr = float(amount_str)
            currency_type = "INR"
            
        db.add_balance(user_id, amount_inr)
        
        # Notify User
        try:
             await client.send_message(user_id, f"💰 **Balance Added!**\n\nAdmin has added **{CURRENCY}{amount_inr:.2f}** to your wallet.\nReview your profile for details.")
        except Exception: pass

        await event.respond(f"✅ Added {amount_str} ({currency_type}) to User `{user_id}`.\n"
                            f"(Credited as {CURRENCY}{amount_inr})")
                            
    except Exception as e:
        await event.respond("Usage: `/addbalance [amount] [user_id]`\nExample: `/addbalance $10 12345`")

@client.on(events.NewMessage(pattern='(?i)/broadcast'))
async def broadcast_cmd(event):
    if not is_admin(event.sender_id): return
    await wiz_bd_start(event)

async def _handle_settopic(event):
    text = (event.raw_text or "").strip()
    print(f"[settopic] received from {event.sender_id} in {event.chat_id}: {text}")
    
    # Allow in log group even if anonymous admin/channel post
    if event.sender_id not in ADMINS:
        if event.chat_id != SOLD_LOG_GROUP_ID:
            await event.respond("❌ Not authorized. Use /settopic in the log group or as an admin.")
            return
    
    parts = text.split()
    if len(parts) < 2:
        await event.respond("Usage: `/settopic [sold|stock|vouch|alert]` (send inside the topic)")
        return
    
    key = parts[1].lower().strip()
    # Accept plural like "alerts"
    if key not in TOPIC_KEY_MAP and key.endswith("s") and key[:-1] in TOPIC_KEY_MAP:
        key = key[:-1]
    if key not in TOPIC_KEY_MAP:
        await event.respond("Invalid topic type. Use: sold, stock, vouch, alert.")
        return

    def _extract_topic_id_from_text(raw_text):
        # Accept t.me/c/<group>/<msg> or t.me/<username>/<msg>
        m = re.search(r"t\.me\/c\/\d+\/(\d+)", raw_text)
        if m:
            return int(m.group(1))
        m = re.search(r"t\.me\/[A-Za-z0-9_]+\/(\d+)", raw_text)
        if m:
            return int(m.group(1))
        nums = re.findall(r"\b\d{3,}\b", raw_text)
        if nums:
            return int(nums[-1])
        return None

    # If user provided a topic id or link, use it directly (works in PM too)
    direct_topic_id = _extract_topic_id_from_text(text) if len(parts) >= 3 or "t.me/" in text else None
    if direct_topic_id:
        cfg_key, label = TOPIC_KEY_MAP[key]
        db.set_config(cfg_key, direct_topic_id)
        print(f"[settopic] {label} -> {direct_topic_id} by {event.sender_id} (direct)")
        await event.respond(f"✅ Bound **{label}** to topic id `{direct_topic_id}`.")
        return
    
    # Try to get topic ID from the message itself (works inside forum topics)
    topic_id = None
    msg_reply = getattr(event.message, "reply_to", None)
    if msg_reply:
        topic_id = getattr(msg_reply, "reply_to_top_id", None) or getattr(msg_reply, "top_msg_id", None)
    
    # If still not found, fall back to replied message (if any)
    if not topic_id:
        reply = await event.get_reply_message()
        if reply:
            reply_to = getattr(reply, "reply_to", None)
            if reply_to:
                topic_id = getattr(reply_to, "reply_to_top_id", None) or getattr(reply_to, "top_msg_id", None) or getattr(reply_to, "reply_to_msg_id", None)
            if not topic_id:
                topic_id = reply.id
    
    if not topic_id:
        await event.respond(
            "Send this command inside the topic (no reply needed), "
            "or reply to any message in the topic.\n"
            "You can also use: `/settopic alert <topic_id or t.me link>`"
        )
        return
    
    cfg_key, label = TOPIC_KEY_MAP[key]
    db.set_config(cfg_key, topic_id)
    print(f"[settopic] {label} -> {topic_id} by {event.sender_id}")
    await event.respond(f"✅ Bound **{label}** to topic id `{topic_id}`.")

@client.on(events.NewMessage(pattern=r'(?i)^/settopic(?:@\w+)?(?:\s+.*)?$'))
async def set_topic_cmd(event):
    await _handle_settopic(event)

@client.on(events.NewMessage())
async def set_topic_fallback(event):
    text = (event.raw_text or "").strip().lower()
    if text.startswith("/settopic"):
        await _handle_settopic(event)

# Keep only necessary commands
@client.on(events.NewMessage(pattern='(?i)/editprice'))
@client.on(events.NewMessage(pattern='/editprice'))
async def edit_price_cmd(event):
    if not is_admin(event.sender_id): return
    try:
        args = event.text.split(" ")
        db.update_price(int(args[1]), float(args[2]))
        await event.respond("✅ Price Updated")
    except Exception: pass

@client.on(events.NewMessage(pattern='(?i)/adddiscount'))
async def add_discount_cmd(event):
    if not is_admin(event.sender_id): return
    # Usage: /adddiscount 10 user_id
    try:
        parts = event.text.split(" ")
        percent = float(parts[1])
        user_id = int(parts[2])
        
        db.set_discount(user_id, percent)
        await event.respond(f"✅ **Discount Added!**\nUser `{user_id}` will get **{percent}% OFF** on all purchases.")
    except Exception:
        await event.respond("❌ Usage: `/adddiscount [percent] [user_id]`\nExample: `/adddiscount 10 1234567`")

@client.on(events.NewMessage(pattern='(?i)/deldiscount'))
async def del_discount_cmd(event):
    if not is_admin(event.sender_id): return
    # Usage: /deldiscount user_id
    try:
        parts = event.text.split(" ")
        user_id = int(parts[1])
        
        db.set_discount(user_id, 0.0)
        await event.respond(f"✅ **Discount Removed** for User `{user_id}`.")
    except Exception:
         await event.respond("❌ Usage: `/deldiscount [user_id]`")

@client.on(events.NewMessage(pattern='(?i)/users'))
async def users_cmd(event):
    if not is_admin(event.sender_id): return
    await wiz_users_start(event)

# Help buttons
# --- Delete Stock Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_del_start"))
async def wiz_del_start(event):
    if not is_admin(event.sender_id): return
    
    cats = db.get_categories()
    if not cats:
        await event.answer("No categories!", alert=True)
        return

    buttons = []
    for c in cats:
        buttons.append([Button.inline(c[1], f"wiz_del_cat_{c[0]}")])
        
    if hasattr(event, 'data'):
        await event.edit("**🗑️ Delete Stock Wizard**\n\nSelect **Category**:", buttons=buttons)
    else:
        await event.respond("**🗑️ Delete Stock Wizard**\n\nSelect **Category**:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_del_cat_(\d+)"))
async def wiz_del_pick_prod(event):
    cat_id = int(event.data.decode().split('_')[3])
    products = db.get_active_products(cat_id, is_admin=True) # All products
    
    if not products:
        await event.answer("No products found.", alert=True)
        return

    buttons = []
    for p in products:
        buttons.append([Button.inline(p[2], f"wiz_del_prod_{p[0]}")])
        
    await event.edit("**🗑️ Delete Stock Wizard**\n\nSelect **Product** to clear stock for:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_del_prod_(\d+)"))
async def wiz_del_confirm(event):
    prod_id = int(event.data.decode().split('_')[3])
    
    # Get current count
    count = db.get_stock_count(prod_id)
    
    msg = (f"**CONFIRM DELETION**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Are you sure you want to delete **{count}** unsold items for Product ID {prod_id}?\n"
           f"This action cannot be undone.")
           
    buttons = [
        [Button.inline("✅ Yes, Delete All", f"wiz_del_do_{prod_id}")],
        [Button.inline("❌ Cancel", b"admin_home")] # Need admin_home or back
    ]
    await event.edit(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_del_do_(\d+)"))
async def wiz_del_execute(event):
    prod_id = int(event.data.decode().split('_')[3])
    
    deleted = db.delete_unsold_stock(prod_id)
    
    await event.edit(f"✅ **Deleted {deleted} items.**", buttons=[[Button.inline("🔙 Admin Panel", b"admin_back")]])

# --- Edit Price Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_price_start"))
async def wiz_price_start(event):
    if not is_admin(event.sender_id): return
    
    cats = db.get_categories()
    if not cats:
        await event.answer("No categories!", alert=True)
        return

    buttons = []
    for c in cats:
        buttons.append([Button.inline(c[1], f"wiz_price_cat_{c[0]}")])
    
    if hasattr(event, 'data'):
        await event.edit("**💰 Edit Price Wizard**\n\nSelect **Category**:", buttons=buttons)
    else:
        await event.respond("**💰 Edit Price Wizard**\n\nSelect **Category**:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_price_cat_(\d+)"))
async def wiz_price_pick_prod(event):
    cat_id = int(event.data.decode().split('_')[3])
    products = db.get_active_products(cat_id, is_admin=True)
    
    if not products:
        await event.answer("No products found.", alert=True)
        return

    buttons = []
    for p in products:
        buttons.append([Button.inline(f"{p[2]} ({CURRENCY}{p[4]})", f"wiz_price_prod_{p[0]}")])
        
    await event.edit("**💰 Edit Price Wizard**\n\nSelect **Product** to edit price:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_price_prod_(\d+)"))
async def wiz_price_input(event):
    prod_id = int(event.data.decode().split('_')[3])
    
    admin_states[event.sender_id] = {
        "state": "price_edit_val",
        "prod_id": prod_id
    }
    
    await event.respond(f"**💰 Editing Price for Product ID {prod_id}**\n\n"
                        f"Enter the new **Price** (Number only):")
    await event.answer()

@client.on(events.CallbackQuery(pattern=b"admin_back"))
async def admin_back_handler(event):
    await admin_panel(event)

# --- Global Discount Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_disc_global"))
async def wiz_disc_global(event):
    if not is_admin(event.sender_id): return
    admin_states[event.sender_id] = {"state": "global_disc_val"}
    
    current = db.get_config("global_discount") or "0"
    msg = f"**🏷️ Global Discount Wizard**\n\nCurrent Discount: **{current}%**\n\nEnter new Discount % (0 to disable):"
    if hasattr(event, 'data'):
        await event.edit(msg)
    else:
        await event.respond(msg)

# --- Category Discount Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_disc_cat"))
async def wiz_disc_cat(event):
    if not is_admin(event.sender_id): return
    
    cats = db.get_categories()
    if not cats:
        await event.answer("No categories!", alert=True)
        return

    buttons = []
    for c in cats:
        buttons.append([Button.inline(f"{c[1]} ({c[2]}%)", f"wiz_disc_cat_pick_{c[0]}")])
        
    if hasattr(event, 'data'):
        await event.edit("**🏷️ Category Discount Wizard**\n\nSelect a Category:", buttons=buttons)
    else:
        await event.respond("**🏷️ Category Discount Wizard**\n\nSelect a Category:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_disc_cat_pick_(\d+)"))
async def wiz_disc_cat_input(event):
    cat_id = int(event.data.decode().split('_')[4])
    admin_states[event.sender_id] = {"state": "cat_disc_val", "cat_id": cat_id}
    
    current = db.get_category_discount(cat_id)
    await event.edit(f"**🏷️ Set Category Discount**\n\nCurrent: **{current}%**\n"
                     f"Enter new Discount % (0 to disable):")

# Update Wizard Handler


# --- Delete Category Wizard ---
@client.on(events.CallbackQuery(pattern=b"wiz_del_cat_start"))
async def wiz_del_cat_start(event):
    if not is_admin(event.sender_id): return
    
    cats = db.get_categories()
    if not cats:
        await event.answer("No categories!", alert=True)
        return

    buttons = []
    for c in cats:
        buttons.append([Button.inline(c[1], f"wiz_dc_conf_{c[0]}")])
        
    if hasattr(event, 'data'):
        await event.edit("**🗑️ Delete Category**\n\nSelect a Category to **PERMANENTLY DELETE**:", buttons=buttons)
    else:
        await event.respond("**🗑️ Delete Category**\n\nSelect a Category to **PERMANENTLY DELETE**:", buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_dc_conf_(\d+)"))
async def wiz_del_cat_confirm(event):
    cat_id = int(event.data.decode().split('_')[3])
    
    msg = (f"**DANGER ZONE**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Are you sure you want to delete this Category?\n"
           f"All Products & Stock inside it will be permanently deleted.")
           
    buttons = [
        [Button.inline("✅ Yes, Delete Everything", f"wiz_dc_do_{cat_id}")],
        [Button.inline("❌ Cancel", b"admin_home")]
    ]
    await event.edit(msg, buttons=buttons)

@client.on(events.CallbackQuery(pattern=r"wiz_dc_do_(\d+)"))
async def wiz_del_cat_do(event):
    cat_id = int(event.data.decode().split('_')[3])
    db.delete_category(cat_id)
    await event.edit("✅ **Category Deleted!**", buttons=[[Button.inline("🔙 Admin Panel", b"admin_back")]])

