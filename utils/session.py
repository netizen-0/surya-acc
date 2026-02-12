import os
import asyncio
from telethon import TelegramClient, events, functions, types, password as pwmod, errors
from telethon.sessions import StringSession
from config import API_ID, API_HASH

async def parse_session_file(file_path):
    """
    Parses a Telethon .session file (SQLite) and returns:
    - session_string: The StringSession representation
    - phone: The phone number (if available via GetMe check, else None)
    - is_valid: Boolean indicating if the session is active
    - has_2fa: Boolean indicating if 2FA password is enabled
    - hint: 2FA hint (if available)
    """
    try:
        # Check if file exists
        if not os.path.exists(file_path):
            return None, None, False, False, None

        # Prepare a temporary client to read the session file
        # Telethon expects session name without extension if it's a file path
        session_name = file_path.replace('.session', '')
        
        # We use a custom path context
        client = TelegramClient(session_name, API_ID, API_HASH)
        
        # We need to access the session data WITHOUT connecting initially if possible,
        # but to verify validity and get phone, we MUST connect.
        # Connecting might trigger 2FA or block if we are unlucky, but for a stock checker it's necessary.
        
        await client.connect()
        
        if not await client.is_user_authorized():
            await client.disconnect()
            return None, None, False, False, None
            
        me = await client.get_me()
        phone = f"+{me.phone}" if me.phone else f"ID: {me.id}"

        # Check 2FA (cloud password) status
        has_2fa = False
        hint = None
        try:
            pwd = await client(functions.account.GetPasswordRequest())
            has_2fa = bool(getattr(pwd, "has_password", False))
            hint = getattr(pwd, "hint", None)
        except Exception:
            pass
        
        # Convert to StringSession
        # We do this manually to avoid saving to a new file, accessing the in-memory properties
        string_session = StringSession()
        string_session.set_dc(client.session.dc_id, client.session.server_address, client.session.port)
        string_session.auth_key = client.session.auth_key
        
        saved_string = string_session.save()
        
        await client.disconnect()
        
        return saved_string, phone, True, has_2fa, hint
        
    except Exception as e:
        print(f"Error parsing session: {e}")
        return None, None, False, False, None

async def check_otp_status(session_string):
    """
    Checks for the latest OTP code from Telegram (777000 or 42777).
    Returns: (status_text, found_otp_code)
    """
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    try:
        await client.connect()
        
        if not await client.is_user_authorized():
            await client.disconnect()
            return "❌ Session invalid or expired.", None

        # Check last few messages from 777000 or 42777
        # We check the history.
        otp_code = None
        
        # Sources to check
        sources = [777000, 42777]
        
        import re
        
        for source in sources:
            try:
                # Get last message
                messages = await client.get_messages(source, limit=1)
                if messages:
                    msg = messages[0]
                    # Check if message is recent (e.g. within last 2 minutes?) 
                    # For now just get the code. User is manually checking.
                    
                    # Regex for 5 digit code
                    code_match = re.search(r'\b\d{5}\b', msg.text)
                    if code_match:
                        otp_code = code_match.group(0)
                        # We found a code!
                        break
            except Exception:
                pass
        
        await client.disconnect()
        
        if otp_code:
            return f"✅ **OTP FOUND:** `{otp_code}`", otp_code
        else:
            return "⚠️ No OTP found yet. Please request it and try again.", None
            
    except Exception as e:
        return f"❌ Error checking OTP: {str(e)}", None



async def reset_other_authorizations(session_string, timeout=12):
    """
    Resets other active authorizations for the given session.
    Returns: (success: bool, error_message: str|None)
    """
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    try:
        await asyncio.wait_for(client.connect(), timeout=timeout)

        if not await client.is_user_authorized():
            return False, "unauthorized"

        await client(functions.auth.ResetAuthorizationsRequest())
        return True, None
    except Exception as e:
        return False, str(e)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def logout_current_authorization(session_string, timeout=12):
    """
    Logs out the current session only (does NOT remove other devices).
    Returns: (success: bool, error_message: str|None)
    """
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    try:
        await asyncio.wait_for(client.connect(), timeout=timeout)

        if not await client.is_user_authorized():
            return False, "unauthorized"

        # Primary: log out current authorization directly
        try:
            await client(functions.auth.LogOutRequest())
            return True, None
        except Exception as e:
            last_err = e

        # Fallback: try to revoke current auth by hash (some servers may allow it)
        try:
            auths = await client(functions.account.GetAuthorizationsRequest())
            current = None
            for a in getattr(auths, "authorizations", []):
                if getattr(a, "current", False):
                    current = a
                    break

            if not current:
                return False, "current_auth_not_found"

            await client(functions.account.ResetAuthorizationRequest(hash=current.hash))
            return True, None
        except Exception as e:
            return False, str(last_err or e)
    except errors.FloodWaitError as e:
        return False, f"flood_wait_{e.seconds}"
    except errors.AuthKeyUnregisteredError:
        return False, "session_revoked"
    except errors.SessionRevokedError:
        return False, "session_revoked"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def update_2fa_password(session_string, current_password, new_password, hint="default", timeout=12):
    """
    Sets or changes the Telegram 2FA password for the given session.
    Returns: (success: bool, error_message: str|None)
    """
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    try:
        await asyncio.wait_for(client.connect(), timeout=timeout)

        if not await client.is_user_authorized():
            return False, "unauthorized"

        pwd = await client(functions.account.GetPasswordRequest())
        # Match Telethon's internal edit_2fa flow: add random salt bytes
        try:
            pwd.new_algo.salt1 += os.urandom(32)
        except Exception:
            pass

        # If account has no password, ignore provided current_password
        if not getattr(pwd, "has_password", False) and current_password:
            current_password = None

        if current_password:
            password_check = pwmod.compute_check(pwd, current_password)
        else:
            password_check = types.InputCheckPasswordEmpty()

        new_password_hash = pwmod.compute_digest(pwd.new_algo, new_password) if new_password else b""

        await client(functions.account.UpdatePasswordSettingsRequest(
            password=password_check,
            new_settings=types.account.PasswordInputSettings(
                new_algo=pwd.new_algo,
                new_password_hash=new_password_hash,
                hint=hint or "",
                email=None,
                new_secure_settings=None
            )
        ))
        return True, None
    except errors.EmailUnconfirmedError:
        return False, "email_unconfirmed"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def is_session_valid(session_string, timeout=12):
    """
    Lightweight session validation.
    Returns True if the StringSession can connect and is still authorized.
    """
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    try:
        await asyncio.wait_for(client.connect(), timeout=timeout)
        return await client.is_user_authorized()
    except Exception:
        return False
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
