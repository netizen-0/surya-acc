from telethon import events, Button, functions
from telethon.tl.functions.channels import GetParticipantRequest
from telethon.tl.functions.messages import GetHistoryRequest
from telethon.errors import UserNotParticipantError
from telethon.tl.types import ChannelParticipantAdmin, ChannelParticipantCreator
from client_session import client
from config import FORCE_JOIN_CHANNELS, ADMINS
import asyncio

# --- Group Force Join Plugin ---
# Purpose: Deletes messages from users in groups if they haven't joined specific channels.

@client.on(events.NewMessage(incoming=True))
async def force_join_group_middleware(event):
    """
    Validation logic for every message happening in a group.
    """
    # 1. Check if it's a group
    if not event.is_group:
        return

    # 2. Check if Force Join is enabled in config
    if not FORCE_JOIN_CHANNELS:
        return

    sender = await event.get_sender()
    if not sender:
        return

    # 3. Exemptions
    # Exempt Bot Admins (Global Admins)
    if sender.id in ADMINS:
        return
        
    # Optional: Exempt Group Admins (Commented out to force everyone, uncomment if needed)
    # try:
    #     perm = await client.get_permissions(event.chat_id, sender.id)
    #     if perm.is_admin:
    #         return
    # except: pass

    # 4. Check Membership
    missing_channels = []
    
    for channel_id in FORCE_JOIN_CHANNELS:
        try:
            # Check participation
            await client(GetParticipantRequest(channel=channel_id, participant=sender.id))
        except UserNotParticipantError:
            missing_channels.append(channel_id)
        except ValueError:
             # Could not find entity
             print(f"Force Join Error: Copy verify Channel ID {channel_id} is correct/bot is admin.")
             continue
        except Exception as e:
            # Other errors (permissions, etc)
            # If bot isn't admin in the channel, it can't check. 
            # We skip to avoid blocking users due to bot config error.
            print(f"Error checking {channel_id}: {e}")
            continue

    # 5. Take Action if Missing
    if missing_channels:
        # A. Delete the unauthorized message
        try:
            await event.delete()
        except Exception as e:
            # Bot might not be admin in the group
            print(f"Failed to delete message in {event.chat_id}: {e}")
            return 

        # B. Prepare Warning with Buttons
        buttons = []
        for ch in missing_channels:
            try:
                # Try to get Link
                # Best effort to resolve channel
                entity = await client.get_entity(ch)
                
                # Use username if available
                if hasattr(entity, 'username') and entity.username:
                    url = f"https://t.me/{entity.username}"
                    name = entity.title or entity.username
                else:
                    # If private, try to create an export logic or use generic
                    # This is just a fallback for private channels without username
                    # Ideally, user should provide Public Username or Bot must generate invite link
                    url = f"https://t.me/c/{str(ch).replace('-100', '')}/1" 
                    name = getattr(entity, 'title', f"Channel {ch}")

                buttons.append([Button.url(f"Join {name}", url)])
            except:
                # Fallback if we can't fetch entity (rare)
                buttons.append([Button.url(f"Join Channel", f"https://t.me/telegram")])

        text = (f"Hello **{sender.first_name}**,\n\n"
                f"**Access Denied**\n"
                f"You must join our channels to send messages in this group.\n\n"
                f"Join below and try again!")

        # C. Send Warning
        try:
            warning_msg = await event.respond(text, buttons=buttons)
            
            # D. Auto-Delete Warning after 15 seconds
            await asyncio.sleep(15)
            await warning_msg.delete()
        except:
            pass
