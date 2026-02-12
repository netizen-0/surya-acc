from telethon import events, Button
import urllib.parse
from client_session import client
from database import db

@client.on(events.CallbackQuery(pattern=b"referral"))
async def referral_handler(event):
    sender = await event.get_sender()
    user_id = sender.id
    
    # Get referral stats
    stats = db.get_referral_stats(user_id)
    
    # Get bot info to create proper referral link
    bot_info = await client.get_me()
    bot_username = bot_info.username
    
    # Generate referral link
    referral_link = f"https://t.me/{bot_username}?start={user_id}"
    
    # Calculate Surya Coins
    deg_coins = stats['total_coins_earned']
    
    # Create beautiful referral message
    msg = (f"**REFERRAL SYSTEM**\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"Share this link with your friends and earn rewards!\n\n"
           f"• Rewards: Earn **Surya Coins** for every purchase your referrals make!\n"
           f"• Currency: **1 Surya Coin = ₹1**\n\n"
           f"**Your Referral Link:**\n"
           f"`{referral_link}`\n\n"
           f"━━━━━━━━━━━━━━━━━━━━\n\n"
           f"**YOUR STATS**\n"
           f"• Total Referrals: `{stats['total_referrals']}`\n"
           f"• Coins Earned: `{stats['total_coins_earned']:.1f}`\n\n"
           f"💰 **Surya Coins:** `{deg_coins:.1f}`\n\n"
           f"**How it works:**\n"
           f"1. Share your link with friends\n"
           f"2. They join and buy any product\n"
           f"3. You get 8% commission instantly!")
    
    # Encode share text
    share_text = urllib.parse.quote("Join this amazing store and get the best digital products instantly! 🚀")
    share_url = f"https://t.me/share/url?url={referral_link}&text={share_text}"
    
    buttons = [
        [Button.url("📤 Share Link", share_url)],
        [Button.inline("🏠 Back to Home", b"back_home")]
    ]
    
    await event.edit(msg, buttons=buttons)

# Profile handler removed (using wallet.py version)

@client.on(events.CallbackQuery(pattern=b"order_history"))
async def order_history_handler(event):
    sender = await event.get_sender()
    user_id = sender.id
    
    orders = db.get_user_orders(user_id)
    
    if not orders:
        msg = (f"**ORDER HISTORY**\n"
               f"━━━━━━━━━━━━━━━━━━━━\n\n"
               f"No orders found! Visit the shop to get your first item.")
    else:
        msg = (f"**ORDER HISTORY**\n"
               f"━━━━━━━━━━━━━━━━━━━━\n\n"
               f"Showing your last 10 orders:\n\n")
        
        for idx, order in enumerate(orders[:10], 1):
            date, product_name, amount, _ = order
            msg += f"📦 **{product_name}**\n"
            msg += f"💰 ₹{amount:.2f} | 📅 {date}\n\n"
        msg += f"━━━━━━━━━━━━━━━━━━━━"
    
    buttons = [[Button.inline("🔙 Back to Profile", b"profile")]]
    
    await event.edit(msg, buttons=buttons)
