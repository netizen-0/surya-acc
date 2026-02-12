from telethon import functions, types
from database import db
from config import SOLD_LOG_GROUP_ID

async def get_or_create_topic(client, group_id, title, config_key):
    # Check DB first
    existing_id = db.get_config(config_key)
    if existing_id:
        try:
            return int(existing_id)
        except Exception:
            pass
    
    # If Telethon version doesn't support forum topic creation, just return None
    if not hasattr(functions.channels, "CreateForumTopicRequest"):
        return None
    
    # Create new topic
    try:
        # Check if group is a forum? We assume yes based on request.
        result = await client(functions.channels.CreateForumTopicRequest(
            channel=group_id,
            title=title
        ))
        # Parse result to find the topic ID (service message id)
        topic_id = None
        for update in result.updates:
            msg = getattr(update, "message", None)
            if isinstance(msg, types.MessageService) and isinstance(msg.action, types.MessageActionTopicCreate):
                topic_id = msg.id
                break
        
        if topic_id:
            db.set_config(config_key, topic_id)
            return topic_id
            
    except Exception as e:
        print(f"Error creating topic '{title}': {e}")
        return None

async def send_log(client, category, message, file=None):
    """
    category: 'sold', 'stock', 'feedback'
    """
    if not SOLD_LOG_GROUP_ID: return
    
    topic_map = {
        "sold": ("🛒 Sold Accounts", "topic_sold_id"),
        "stock": ("📥 Stock Updates", "topic_stock_id"),
        "vouch": ("⭐ Vouches", "topic_vouch_id"),
        "alert": ("⚠️ Stock Alerts", "topic_alert_id")
    }
    
    if category not in topic_map: return
    
    title, key = topic_map[category]
    
    async def _send(to_topic_id):
        if file:
            await client.send_file(SOLD_LOG_GROUP_ID, file, caption=message, reply_to=to_topic_id)
        else:
            await client.send_message(SOLD_LOG_GROUP_ID, message, reply_to=to_topic_id)
    
    topic_id = await get_or_create_topic(client, SOLD_LOG_GROUP_ID, title, key)
    
    if topic_id:
        try:
            await _send(topic_id)
            return
        except Exception as e:
            print(f"Failed to send log to topic {topic_id}: {e}")
    
    # Retry by recreating topic (handles deleted/invalid ids)
    try:
        db.set_config(key, "")
    except Exception:
        pass
        
    topic_id = await get_or_create_topic(client, SOLD_LOG_GROUP_ID, title, key)
    if topic_id:
        try:
            await _send(topic_id)
            return
        except Exception as e:
            print(f"Failed to send log to new topic {topic_id}: {e}")
    
    # Fallback to general group
    try:
        if file:
            await client.send_file(SOLD_LOG_GROUP_ID, file, caption=message)
        else:
            await client.send_message(SOLD_LOG_GROUP_ID, message)
    except Exception:
        pass
