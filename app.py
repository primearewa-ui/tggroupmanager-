import os
import json
import time
import logging
import random
import re
from typing import Any
from fastapi import FastAPI, Request, HTTPException
import httpx

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("groupguard")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or "0")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "GroupGuardManagerBot").lstrip("@")
BOT_NAME = "GROUPGUARD 👑 | Premium Manager"
BOT_DESCRIPTION = (
    "Your community, protected. Welcome members, verify newcomers, stop spam, "
    "manage moderation and grow your Telegram groups."
)
BOT_SHORT_DESCRIPTION = "Premium group protection, moderation and automation."
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/ahmadxnaseeru")
CHANNEL_URL = os.getenv("CHANNEL_URL", "")

if not BOT_TOKEN:
    log.warning("BOT_TOKEN is not configured. Add it in your hosting environment.")
if not OWNER_ID:
    log.warning("OWNER_ID is not configured. Set it to your numeric Telegram user ID.")

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
app = FastAPI(title="GROUPGUARD", version="1.0.0")

FREE_DEFAULTS = {
    "welcome": True,
    "verification": True,   # Free for all groups
    "antispam": True,
    "link_filter": False,
    "rules": True,
    "service_cleanup": True,
    "auto_mute": False,
    "scheduled_posts": False,
    "advanced_analytics": False,
    "custom_welcome": False,
    "keyword_filter": False,
    "raid_protection": False,
    "auto_reply": False,
}
PREMIUM_FEATURES = {
    "auto_mute", "scheduled_posts", "advanced_analytics",
    "custom_welcome", "keyword_filter", "raid_protection", "auto_reply"
}
FEATURE_LABELS = {
    "welcome": "Welcome messages",
    "verification": "New-member verification",
    "antispam": "Anti-spam protection",
    "link_filter": "Link filter",
    "rules": "Group rules",
    "service_cleanup": "Service-message cleanup",
    "auto_mute": "Automatic spam muting",
    "scheduled_posts": "Scheduled announcements",
    "advanced_analytics": "Advanced analytics",
    "custom_welcome": "Custom welcome design",
    "keyword_filter": "Keyword filter",
    "raid_protection": "Raid protection",
    "auto_reply": "Automatic replies",
}

async def tg(method: str, data: dict | None = None):
    if not BOT_TOKEN:
        return {"ok": False, "description": "BOT_TOKEN is not configured"}
    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.post(f"{API}/{method}", json=data or {})
        try:
            result = response.json()
        except Exception:
            result = {"ok": False, "description": response.text}
        if not result.get("ok"):
            log.warning("Telegram %s failed: %s", method, result.get("description"))
        return result

async def db_get(key: str, default=None):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        return default
    headers = {"apikey": SUPABASE_SERVICE_ROLE_KEY,
               "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(
                f"{SUPABASE_URL}/rest/v1/app_data",
                params={"key": f"eq.{key}", "select": "value"},
                headers=headers,
            )
            r.raise_for_status()
            rows = r.json()
            return rows[0]["value"] if rows else default
    except Exception as e:
        log.error("Database read failed for %s: %s", key, e)
        return default

async def db_set(key: str, value: Any):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        log.error("Database is not configured; cannot persist %s", key)
        return False
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                f"{SUPABASE_URL}/rest/v1/app_data?on_conflict=key",
                headers=headers,
                json={"key": key, "value": value, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
            )
            r.raise_for_status()
        return True
    except Exception as e:
        log.error("Database write failed for %s: %s", key, e)
        return False

def user_key(user_id): return f"user:{user_id}"
def group_key(chat_id): return f"group:{chat_id}"
def sub_key(chat_id): return f"sub:{chat_id}"
def user_sub_key(user_id): return f"user_sub:{user_id}"
def pending_key(user_id): return f"pending:{user_id}"

async def remember_user(user):
    if not user or not user.get("id"): return
    key = user_key(user["id"])
    old = await db_get(key, {})
    old.update({
        "id": user["id"], "first_name": user.get("first_name", ""),
        "username": user.get("username", ""), "last_seen": int(time.time())
    })
    await db_set(key, old)

async def remember_group(chat):
    if not chat or chat.get("type") not in ("group", "supergroup"): return
    key = group_key(chat["id"])
    old = await db_get(key, {})
    old.update({"id": chat["id"], "title": chat.get("title", ""),
                "type": chat.get("type"), "last_seen": int(time.time())})
    await db_set(key, old)

async def group_settings(chat_id):
    settings = await db_get(f"settings:{chat_id}", {})
    merged = dict(FREE_DEFAULTS)
    merged.update(settings or {})
    return merged

async def save_settings(chat_id, settings):
    return await db_set(f"settings:{chat_id}", settings)

def subscription_active(sub):
    return bool(sub and sub.get("active") and (sub.get("expires_at", 0) == 0 or sub.get("expires_at", 0) > time.time()))

async def is_premium(chat_id, user_id=None):
    # A paid group subscription belongs to the group. A gifted user subscription
    # belongs to that Telegram user and can unlock features in groups they manage.
    group_sub = await db_get(sub_key(chat_id), {})
    if subscription_active(group_sub):
        return True
    if user_id is not None:
        gifted = await db_get(user_sub_key(user_id), {})
        return subscription_active(gifted)
    return False

async def user_is_owner(user_id):
    return OWNER_ID != 0 and int(user_id) == OWNER_ID

def inline(rows):
    return {"inline_keyboard": rows}

def btn(text, data=None, url=None):
    if url: return {"text": text, "url": url}
    return {"text": text, "callback_data": data}

async def send(chat_id, text, keyboard=None, **extra):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if keyboard: payload["reply_markup"] = inline(keyboard)
    payload.update(extra)
    return await tg("sendMessage", payload)

async def edit(chat_id, message_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
               "parse_mode": "HTML", "disable_web_page_preview": True}
    if keyboard: payload["reply_markup"] = inline(keyboard)
    return await tg("editMessageText", payload)

async def answer_callback(callback_id, text=None, alert=False):
    data = {"callback_query_id": callback_id, "show_alert": alert}
    if text: data["text"] = text[:190]
    return await tg("answerCallbackQuery", data)

def main_menu(owner=False):
    rows = [
        [btn("🛡️ Group Protection", "menu:protection"), btn("👋 Welcome & Join", "menu:welcome")],
        [btn("⚙️ Group Tools", "menu:tools"), btn("📊 Analytics", "menu:analytics")],
        [btn("👑 Premium Plans", "menu:premium"), btn("🎨 Personalise", "menu:personalise")],
        [btn("📖 Help & Commands", "menu:help"), btn("💬 Support", url=SUPPORT_URL)],
    ]
    if owner:
        rows.append([btn("👑 Owner Control Center", "admin:home")])
    if CHANNEL_URL:
        rows.append([btn("📢 Official Channel", url=CHANNEL_URL)])
    return rows

def category_menu(category, settings):
    categories = {
        "protection": ["antispam", "link_filter", "auto_mute", "keyword_filter", "raid_protection"],
        "welcome": ["welcome", "verification", "custom_welcome", "service_cleanup"],
        "tools": ["rules", "scheduled_posts", "auto_reply"],
        "analytics": ["advanced_analytics"],
        "personalise": ["custom_welcome"],
    }
    names = {
        "protection": "🛡️ <b>GROUP PROTECTION</b>",
        "welcome": "👋 <b>WELCOME & JOIN</b>",
        "tools": "⚙️ <b>GROUP TOOLS</b>",
        "analytics": "📊 <b>ANALYTICS</b>",
        "personalise": "🎨 <b>PERSONALISE YOUR GROUP</b>",
    }
    rows = []
    for key in categories.get(category, []):
        active = settings.get(key, FREE_DEFAULTS.get(key, False))
        premium_mark = " 👑" if key in PREMIUM_FEATURES else ""
        rows.append([btn(f"{'🟢' if active else '⚫'} {FEATURE_LABELS[key]}{premium_mark}",
                         f"toggle:{key}")])
    rows.append([btn("⬅️ Main menu", "menu:home")])
    return names.get(category, "Menu"), rows

async def welcome_text(user):
    first = (user or {}).get("first_name", "there")
    return (
        f"👑 <b>WELCOME TO GROUPGUARD</b>\n"
        f"<i>Your community. Protected.</i>\n\n"
        f"Hello, {escape_html(first)}! I'm your premium Telegram group manager.\n\n"
        f"🛡️ Protect your community from spam.\n"
        f"👋 Welcome and verify new members.\n"
        f"⚙️ Automate everyday group tasks.\n"
        f"📊 Understand your community better.\n\n"
        f"<b>Choose a category below to get started.</b>"
    )

def escape_html(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))

async def send_home(chat_id, user):
    owner = await user_is_owner(user["id"])
    return await send(chat_id, await welcome_text(user), main_menu(owner))

async def set_profile():
    await tg("setMyName", {"name": BOT_NAME})
    await tg("setMyDescription", {"description": BOT_DESCRIPTION})
    await tg("setMyShortDescription", {"short_description": BOT_SHORT_DESCRIPTION})
    commands = [
        {"command": "start", "description": "Open the premium main menu"},
        {"command": "menu", "description": "Open feature categories"},
        {"command": "setup", "description": "Configure this group or bot"},
        {"command": "help", "description": "View help and commands"},
        {"command": "premium", "description": "Explore premium plans"},
        {"command": "admin", "description": "Open owner control center"},
        {"command": "rules", "description": "Show group rules"},
        {"command": "id", "description": "Show this chat and user ID"},
        {"command": "groupid", "description": "Show this group ID"},
        {"command": "referral", "description": "View your referral link and stats"},
    ]
    await tg("setMyCommands", {"commands": commands})
    await tg("setChatMenuButton", {"menu_button": {"type": "commands"}})

async def premium_menu(chat_id, message_id=None):
    text = (
        "👑 <b>GROUPGUARD PREMIUM</b>\n"
        "<i>More control. More automation. A stronger community.</i>\n\n"
        "✨ <b>PRO</b> — advanced moderation, custom welcome designs, "
        "scheduled announcements, keyword filters, auto-replies and analytics.\n\n"
        "🏆 <b>BUSINESS</b> — higher group limits and expanded community tools.\n\n"
        "🆓 <b>Always free:</b> member verification, basic anti-spam, welcome "
        "messages, rules and essential moderation.\n\n"
        "Premium prices and available Stars options are shown at checkout."
    )
    keyboard = [[btn("👑 Subscribe to Pro", "buy:pro")],
                [btn("🏆 Subscribe to Business", "buy:business")],
                [btn("🔄 Check subscription", "premium:status")],
                [btn("⬅️ Main menu", "menu:home")]]
    if message_id:
        return await edit(chat_id, message_id, text, keyboard)
    return await send(chat_id, text, keyboard)

async def owner_panel(chat_id, message_id=None):
    text = (
        "👑 <b>GROUPGUARD OWNER CONTROL CENTER</b>\n"
        "<i>Private business administration</i>\n\n"
        "📈 Monitor users, groups and subscriptions.\n"
        "📣 Broadcast announcements.\n"
        "🎁 Gift or revoke premium access.\n"
        "🧰 Manage bot configuration and safety.\n\n"
        "<b>Owner commands</b>\n"
        "<code>/stats</code> — business overview\n"
        "<code>/broadcast</code> — start a broadcast\n"
        "<code>/giftpremium USER_ID DAYS</code> — gift a user\n"
        "<code>/grantpremium GROUP_ID DAYS</code> — grant group premium\n"
        "<code>/revoke GROUP_ID</code> — revoke group premium\n"
        "<code>/groupid</code> — show a group's ID\n"
        "<code>/users</code> — registered users\n"
        "<code>/groups</code> — registered groups\n"
        "<code>/setup</code> — setup wizard"
    )
    keyboard = [
        [btn("📊 Statistics", "admin:stats"), btn("📣 Broadcast", "admin:broadcast")],
        [btn("🎁 Gift Premium", "admin:gift"), btn("👥 Users & Groups", "admin:directory")],
        [btn("👑 Subscriptions", "admin:subs"), btn("⚙️ Bot Setup", "admin:setup")],
        [btn("⬅️ Main menu", "menu:home")]
    ]
    if message_id: return await edit(chat_id, message_id, text, keyboard)
    return await send(chat_id, text, keyboard)

async def count_keys(prefix):
    # Supabase REST can return keys with a prefix. Used only for owner reports.
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY: return []
    headers = {"apikey": SUPABASE_SERVICE_ROLE_KEY,
               "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}"}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f"{SUPABASE_URL}/rest/v1/app_data",
                params={"key": f"like.{prefix}*", "select": "key,value", "limit": "1000"},
                headers=headers)
            r.raise_for_status()
            return r.json()
    except Exception as e:
        log.error("Count query failed: %s", e)
        return []

async def send_broadcast_prompt(chat_id, user_id):
    await db_set(pending_key(user_id), {"action": "broadcast", "created": int(time.time())})
    await send(chat_id, "📣 <b>BROADCAST COMPOSER</b>\n\nSend the announcement text now. I'll preview it before delivery.\n\nSend /cancel to stop.")

HINTS = {"custom_welcome": "/setwelcome Hello {name}!", "keyword_filter": "/block word",
         "auto_reply": "/reply price = Our price list is pinned", "scheduled_posts": "/schedule 60 Your message",
         "advanced_analytics": "/analytics", "raid_protection": "Works automatically", "auto_mute": "Works with anti-spam"}
COMMAND_FEATURE = {"/setwelcome": "custom_welcome", "/block": "keyword_filter", "/unblock": "keyword_filter",
                   "/reply": "auto_reply", "/schedule": "scheduled_posts", "/analytics": "advanced_analytics"}

async def tap_effect(cb):
    # Every second button tap in private chat gets an animated effect
    chat = cb.get("message", {}).get("chat", {})
    if chat.get("type") != "private": return
    key = f"clicks:{cb['from']['id']}"
    count = (await db_get(key, {})).get("n", 0) + 1
    await db_set(key, {"n": count})
    if count % 2 == 0:
        effect = random.choice(["5046509860389126442", "5104841245755180586", "5159385139981059251", "5107584321108051014"])
        await send(chat["id"], "✨👑 <b>Premium experience</b>", message_effect_id=effect)

async def group_command(chat_id, user_id, command, rest, anonymous):
    member = {} if anonymous else await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
    if not anonymous and member.get("result", {}).get("status") not in ("creator", "administrator"):
        await send(chat_id, "Only a group admin can use this command."); return
    settings = await group_settings(chat_id)
    if command == "/setrules":
        if not rest: await send(chat_id, "Use: <code>/setrules Your rules</code>"); return
        settings["rules_text"] = rest[:2000]
        await save_settings(chat_id, settings)
        await send(chat_id, "✅ Rules saved."); return
    feature = COMMAND_FEATURE[command]
    owner_id = None if anonymous else user_id
    if not await is_premium(chat_id, owner_id):
        owner_id = settings.get("premium_owner_id")
        if not await is_premium(chat_id, owner_id):
            await send(chat_id, "👑 This is a Premium feature. Use /premium to upgrade."); return
    if owner_id: settings["premium_owner_id"] = owner_id
    if command == "/analytics":
        stats = await db_get(f"stats:{chat_id}", {})
        settings["advanced_analytics"] = True
        await save_settings(chat_id, settings)
        await send(chat_id, f"📊 <b>GROUP ANALYTICS</b>\n\n💬 Messages: {stats.get('messages', 0)}\n👋 Joins: {stats.get('joins', 0)}\n"
                            f"🛡️ Removed: {stats.get('removed', 0)}\n\nCounted while analytics is on."); return
    if not rest:
        await send(chat_id, f"Use: <code>{escape_html(HINTS[feature])}</code>"); return
    if command == "/setwelcome":
        settings["welcome_text"] = rest[:1000]; settings["welcome"] = True
    elif command in ("/block", "/unblock"):
        words = set(settings.get("blocked_words", []))
        words.add(rest.lower()) if command == "/block" else words.discard(rest.lower())
        settings["blocked_words"] = sorted(words)[:200]
    elif command == "/reply":
        trigger, _, answer = rest.partition("=")
        if not trigger.strip() or not answer.strip():
            await send(chat_id, f"Use: <code>{escape_html(HINTS[feature])}</code>"); return
        replies = settings.get("auto_replies", {})
        replies[trigger.strip().lower()] = answer.strip()[:1000]
        settings["auto_replies"] = replies
    elif command == "/schedule":
        minutes, _, body = rest.partition(" ")
        if not minutes.isdigit() or not body.strip():
            await send(chat_id, f"Use: <code>{escape_html(HINTS[feature])}</code>"); return
        posts = await db_get(f"posts:{chat_id}", [])
        posts.append({"at": int(time.time()) + int(minutes) * 60, "text": body.strip()[:2000]})
        await db_set(f"posts:{chat_id}", posts[-20:])
    settings[feature] = True
    await save_settings(chat_id, settings)
    await send(chat_id, "✅ Saved and switched on.")

async def post_due(chat_id):
    # No timer on serverless hosting: due posts go out with the next group activity
    posts = await db_get(f"posts:{chat_id}", [])
    due = [p for p in posts if p["at"] <= time.time()]
    if due:
        await db_set(f"posts:{chat_id}", [p for p in posts if p not in due])
        for p in due: await send(chat_id, "📌 " + escape_html(p["text"]))

async def count_stat(chat_id, settings, name):
    if settings.get("advanced_analytics") and await is_premium(chat_id, settings.get("premium_owner_id")):
        stats = await db_get(f"stats:{chat_id}", {})
        stats[name] = stats.get(name, 0) + 1
        await db_set(f"stats:{chat_id}", stats)

async def handle_message(message):
    chat = message.get("chat", {})
    user = message.get("from", {})
    chat_id = chat.get("id")
    user_id = user.get("id")
    text = message.get("text", "") or ""
    if user_id: await remember_user(user)
    if chat.get("type") in ("group", "supergroup"): await remember_group(chat)
    in_group = chat.get("type") in ("group", "supergroup")
    if in_group: await post_due(chat_id)
    if not text:
        if in_group and not message.get("successful_payment"): await moderate_message(message)
        return

    pending = await db_get(pending_key(user_id), {}) if user_id else {}
    if pending.get("action") == "broadcast" and await user_is_owner(user_id):
        if text == "/cancel":
            await db_set(pending_key(user_id), {})
            await send(chat_id, "Broadcast cancelled.")
            return
        await db_set(pending_key(user_id), {"action": "broadcast_confirm", "text": text})
        await send(chat_id, "📝 <b>Broadcast preview</b>\n\n" + escape_html(text),
                   [[btn("🚀 Send to users", "admin:broadcast_users"),
                     btn("📢 Send to groups", "admin:broadcast_groups")],
                    [btn("❌ Cancel", "admin:broadcast_cancel")]])
        return
    if pending.get("action") == "broadcast_confirm" and await user_is_owner(user_id):
        return

    command = text.split()[0].split("@")[0].lower()
    args = text.split()[1:]
    if command in ("/start", "/menu"):
        if command == "/start" and chat.get("type") == "private" and args and args[0].startswith("ref_"):
            try:
                inviter = int(args[0][4:])
                if inviter != user_id:
                    refs = await db_get(f"referrals:{inviter}", [])
                    if user_id not in refs:
                        refs.append(user_id)
                        await db_set(f"referrals:{inviter}", refs[-5000:])
            except (ValueError, TypeError):
                pass
        await send_home(chat_id, user)
    elif command == "/help":
        await send(chat_id,
            "📖 <b>GROUPGUARD HELP</b>\n\n"
            "Add me to your group and promote me to administrator. Then use /setup in the group.\n\n"
            "Use /menu for feature categories, /premium for plans, /rules to view rules, and /id for chat ID.\n\n"
            "Free verification is included for every group. For help, contact support.",
            [[btn("💬 Support", url=SUPPORT_URL), btn("⬅️ Menu", "menu:home")]])
    elif command == "/premium":
        await premium_menu(chat_id)
    elif command in ("/id", "/groupid"):
        if command == "/groupid" and chat.get("type") not in ("group", "supergroup"):
            await send(chat_id, "Use /groupid inside the group whose ID you need.")
        elif command == "/groupid":
            await remember_group(chat)
            await send(chat_id, f"🆔 <b>GROUP ID</b>\n<code>{chat_id}</code>\n\nOwner: use <code>/grantpremium {chat_id} DAYS</code> to gift this group Premium.")
        else:
            await send(chat_id, f"🆔 Chat ID: <code>{chat_id}</code>\nUser ID: <code>{user_id}</code>")
    elif command == "/referral":
        link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"
        stats = await db_get(f"referrals:{user_id}", [])
        await send(chat_id, f"🎉 <b>YOUR INVITE LINK</b>\n\n<code>{link}</code>\n\nSuccessful referrals: <b>{len(stats)}</b>\n\nInvite friends to discover GROUPGUARD. Rewards will be announced when the referral programme launches.", [[btn("📤 Share invite", url=f"https://t.me/share/url?url={link}&text=Try%20GROUPGUARD%20for%20your%20Telegram%20community!")]])
    elif command == "/rules":
        settings = await group_settings(chat_id)
        rules = settings.get("rules_text", "Please be respectful. No spam, scams or harassment. Follow the group topic.")
        await send(chat_id, "📖 <b>GROUP RULES</b>\n\n" + escape_html(rules))
    elif command == "/setup":
        if chat.get("type") in ("group", "supergroup"):
            member = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
            if not member.get("ok") or member["result"].get("status") not in ("creator", "administrator"):
                await send(chat_id, "Only a group owner or administrator can run /setup.")
                return
            await remember_group(chat)
            await send(chat_id,
                "🛠️ <b>GROUP SETUP</b>\n\n"
                "1. Promote GROUPGUARD to administrator.\n"
                "2. Allow deleting messages and restricting members for full protection.\n"
                "3. Open /menu to configure your group.\n\n"
                "Member verification is free. Start with the settings below.",
                [[btn("🛡️ Protection", "menu:protection"), btn("👋 Welcome", "menu:welcome")],
                 [btn("⚙️ Tools", "menu:tools"), btn("📖 Rules", "rules:edit")]])
        else:
            if not await user_is_owner(user_id):
                await send(chat_id, "The private bot setup is reserved for the bot owner.")
                return
            await set_profile()
            await send(chat_id,
                "👑 <b>GROUPGUARD SETUP CHECK</b>\n\n"
                "Bot profile and command menu have been submitted to Telegram.\n"
                "Next: configure the database, add the bot to a test group, promote it, then run /setup in that group.\n\n"
                "If the profile photo has not been set, upload the supplied logo through @BotFather.",
                [[btn("👑 Owner panel", "admin:home"), btn("📖 Help", "menu:help")]])
    elif command == "/admin":
        if await user_is_owner(user_id): await owner_panel(chat_id)
        else: await send(chat_id, "⛔ This command is reserved for the bot owner.")
    elif command == "/stats":
        if not await user_is_owner(user_id): return
        users = await count_keys("user:")
        groups = await count_keys("group:")
        subs = await count_keys("sub:")
        payments = await count_keys("payment:")
        active = sum(1 for x in subs if (x.get("value") or {}).get("active"))
        await send(chat_id, f"📊 <b>BUSINESS STATISTICS</b>\n\n👤 Registered users: <b>{len(users)}</b>\n👥 Registered groups: <b>{len(groups)}</b>\n👑 Subscription records: <b>{len(subs)}</b>\n🟢 Active premium records: <b>{active}</b>\n💳 Payment records: <b>{len(payments)}</b>")
    elif command == "/users":
        if not await user_is_owner(user_id): return
        rows = await count_keys("user:")
        names = [f"• <code>{x['value'].get('id')}</code> — {escape_html(x['value'].get('first_name',''))} (@{escape_html(x['value'].get('username','') or 'no_username')})" for x in rows[:30]]
        await send(chat_id, "👥 <b>REGISTERED USERS</b>\n\n" + ("\n".join(names) if names else "No users recorded."))
    elif command == "/groups":
        if not await user_is_owner(user_id): return
        rows = await count_keys("group:")
        names = [f"• {escape_html(x['value'].get('title','Untitled'))} — <code>{x['value'].get('id')}</code>" for x in rows[:30]]
        await send(chat_id, "👥 <b>REGISTERED GROUPS</b>\n\n" + ("\n".join(names) if names else "No groups recorded."))
    elif command == "/broadcast":
        if await user_is_owner(user_id): await send_broadcast_prompt(chat_id, user_id)
    elif command in ("/giftpremium", "/grantpremium"):
        if not await user_is_owner(user_id): return
        if len(args) < 2:
            usage = "/giftpremium USER_ID DAYS" if command == "/giftpremium" else "/grantpremium GROUP_ID DAYS"
            await send(chat_id, f"Usage: <code>{usage}</code>")
            return
        try:
            target, days = int(args[0]), int(args[1])
            if days < 1 or days > 3650:
                await send(chat_id, "Choose a duration between 1 and 3650 days."); return
            key = user_sub_key(target) if command == "/giftpremium" else sub_key(target)
            previous = await db_get(key, {})
            base = max(int(previous.get("expires_at", 0) or 0), int(time.time())) if subscription_active(previous) else int(time.time())
            expiry = base + days * 86400
            await db_set(key, {"active": True, "plan": "gifted_user" if command == "/giftpremium" else "gifted_group",
                "expires_at": expiry, "gifted_by": user_id, "granted_at": int(time.time())})
            kind = "user" if command == "/giftpremium" else "group"
            await send(chat_id, f"🎁 Premium granted to {kind} <code>{target}</code> for {days} days.\nExpires: <b>{time.strftime('%Y-%m-%d', time.gmtime(expiry))} UTC</b>")
            if command == "/giftpremium":
                notice = await send(target, f"🎁 <b>YOU'VE RECEIVED GROUPGUARD PREMIUM!</b>\n\nYour personal Premium access is active for {days} days. Open /start to explore your benefits.")
                if not notice.get("ok"):
                    await send(chat_id, "⚠️ The gift is saved, but Telegram could not message this user. Ask them to open the bot and send /start.")
        except (ValueError, TypeError):
            await send(chat_id, "Please provide a valid numeric Telegram ID and number of days.")
    elif command == "/revoke":
        if not await user_is_owner(user_id): return
        if not args:
            await send(chat_id, "Usage: <code>/revoke CHAT_ID</code>")
            return
        if not args[0].lstrip("-").isdigit():
            await send(chat_id, "Use a numeric ID."); return
        off = {"active": False, "expires_at": int(time.time())}
        target = int(args[0])
        await db_set(sub_key(target) if target < 0 else user_sub_key(target), off)
        await send(chat_id, "Premium access revoked.")
    elif in_group and (command in COMMAND_FEATURE or command == "/setrules"):
        parts = text.split(maxsplit=1)
        anonymous = message.get("sender_chat", {}).get("id") == chat_id
        await group_command(chat_id, user_id, command, parts[1].strip() if len(parts) > 1 else "", anonymous)
    elif in_group:
        await moderate_message(message)

async def moderate_message(message):
    chat = message["chat"]
    user = message.get("from", {})
    chat_id, user_id = chat["id"], user.get("id")
    if not user_id or user.get("is_bot"): return
    if message.get("sender_chat", {}).get("id") == chat_id: return
    settings = await group_settings(chat_id)
    text = message.get("text", "") or message.get("caption", "") or ""
    await count_stat(chat_id, settings, "messages")
    if settings.get("auto_reply") and await is_premium(chat_id, settings.get("premium_owner_id")):
        for trigger, answer in settings.get("auto_replies", {}).items():
            if re.search(rf"(?<!\w){re.escape(trigger)}(?!\w)", text.lower()):
                await send(chat_id, escape_html(answer), reply_parameters={"message_id": message["message_id"]})
                break
    member = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
    if member.get("ok") and member["result"].get("status") in ("creator", "administrator"):
        return
    text = message.get("text", "") or message.get("caption", "") or ""
    if settings.get("link_filter") and re.search(r"(https?://|t\.me/|www\.)", text, re.I):
        await tg("deleteMessage", {"chat_id": chat_id, "message_id": message["message_id"]})
        await count_stat(chat_id, settings, "removed")
        return
    if settings.get("antispam"):
        key = f"rate:{chat_id}:{user_id}"
        history = await db_get(key, [])
        now = int(time.time())
        history = [t for t in history if now - t < 8]
        history.append(now)
        await db_set(key, history[-10:])
        if len(history) >= 6:
            await tg("deleteMessage", {"chat_id": chat_id, "message_id": message["message_id"]})
            if settings.get("auto_mute") and await is_premium(chat_id, settings.get("premium_owner_id")):
                await tg("restrictChatMember", {"chat_id": chat_id, "user_id": user_id,
                    "permissions": {"can_send_messages": False}, "until_date": now + 300})
            return
    if settings.get("keyword_filter") and await is_premium(chat_id, settings.get("premium_owner_id")):
        words = settings.get("blocked_words", [])
        if any(w.lower() in text.lower() for w in words):
            await tg("deleteMessage", {"chat_id": chat_id, "message_id": message["message_id"]})

async def handle_new_members(message):
    chat = message["chat"]
    await remember_group(chat)
    settings = await group_settings(chat["id"])
    for member in message.get("new_chat_members", []):
        await remember_user(member)
        if member.get("is_bot") and member.get("username", "").lower() == BOT_USERNAME.lower():
            await send(chat["id"], "👑 <b>GROUPGUARD IS READY</b>\n\nThanks for adding me! Promote me to administrator, then a group admin can run /setup.")
            continue
        if member.get("is_bot"): continue
        await count_stat(chat["id"], settings, "joins")
        premium = await is_premium(chat["id"], settings.get("premium_owner_id"))
        if settings.get("raid_protection") and premium:
            now = int(time.time())
            joins = [t for t in await db_get(f"raid:{chat['id']}", []) if now - t < 60] + [now]
            await db_set(f"raid:{chat['id']}", joins[-50:])
            if len(joins) > 5:
                await tg("restrictChatMember", {"chat_id": chat["id"], "user_id": member["id"],
                    "permissions": {"can_send_messages": False}})
                if len(joins) == 6:
                    await send(chat["id"], "🚨 <b>Raid protection:</b> many joins at once. New members are muted; admins can unmute them.")
                continue
        verify = settings.get("verification", True)
        if settings.get("welcome", True) or verify:
            template = "👋 Welcome, {name}! Please read the group rules and enjoy your stay."
            if premium and settings.get("custom_welcome"):
                template = settings.get("welcome_text", template)
            welcome = escape_html(template).replace("{name}", f"<b>{escape_html(member.get('first_name', 'there'))}</b>")
            rows = [[btn("📖 Read group rules", "rules:show")]]
            if verify: rows.append([btn("✅ Verify I'm human", f"verify:{member['id']}")])
            await send(chat["id"], welcome, rows)
        if settings.get("verification", True):
            # Verification is free. Restriction requires can_restrict_members permission.
            await tg("restrictChatMember", {"chat_id": chat["id"], "user_id": member["id"],
                "permissions": {"can_send_messages": False, "can_send_audios": False,
                    "can_send_documents": False, "can_send_photos": False,
                    "can_send_videos": False, "can_send_video_notes": False,
                    "can_send_voice_notes": False, "can_send_polls": False,
                    "can_send_other_messages": False, "can_add_web_page_previews": False}})
            await db_set(f"verify:{chat['id']}:{member['id']}", {"created": int(time.time())})

async def handle_callback(cb):
    data = cb.get("data", "")
    user = cb.get("from", {})
    uid = user.get("id")
    msg = cb.get("message", {})
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")
    await remember_user(user)
    if data == "menu:home":
        await edit(chat_id, message_id, await welcome_text(user), main_menu(await user_is_owner(uid)))
    elif data.startswith("menu:"):
        category = data.split(":", 1)[1]
        if category == "help":
            await edit(chat_id, message_id, "📖 <b>HELP & COMMANDS</b>\n\n/start — Main menu\n/menu — Feature categories\n/setup — Configure a group\n/premium — Subscription plans\n/rules — Group rules\n/id — Show chat and user IDs\n\nAdd GROUPGUARD to your group and promote it to administrator.",
                [[btn("💬 Support", url=SUPPORT_URL)], [btn("⬅️ Main menu", "menu:home")]])
            return
        if category == "premium":
            await premium_menu(chat_id, message_id); return
        settings = await group_settings(chat_id) if str(chat_id).startswith("-") else dict(FREE_DEFAULTS)
        title, rows = category_menu(category, settings)
        await edit(chat_id, message_id, title + "\n\nTap a setting to switch it on or off. 👇", rows)
    elif data.startswith("toggle:"):
        feature = data.split(":", 1)[1]
        # Feature settings are changed only by the group owner/admin, never ordinary members.
        if msg.get("chat", {}).get("type") in ("group", "supergroup"):
            actor = await tg("getChatMember", {"chat_id": chat_id, "user_id": uid})
            if not actor.get("ok") or actor["result"].get("status") not in ("creator", "administrator"):
                await answer_callback(cb["id"], "Only a group owner or administrator can change settings.", True)
                return
        elif not await user_is_owner(uid):
            await answer_callback(cb["id"], "Open the menu inside your group, or contact the bot owner.", True)
            return
        settings = await group_settings(chat_id)
        if feature in PREMIUM_FEATURES and not await is_premium(chat_id, uid):
            await answer_callback(cb["id"], "This is a Premium feature. Open Premium Plans to upgrade.", True)
            await premium_menu(chat_id, message_id); return
        settings[feature] = not settings.get(feature, FREE_DEFAULTS.get(feature, False))
        if feature in PREMIUM_FEATURES and settings[feature]:
            settings["premium_owner_id"] = uid
        await save_settings(chat_id, settings)
        note = f"{FEATURE_LABELS.get(feature, feature)} {'enabled' if settings[feature] else 'disabled'}"
        if settings[feature] and feature in HINTS: note += f"\n{HINTS[feature]}"
        await answer_callback(cb["id"], note, feature in HINTS and settings[feature])
        # Re-render the category containing this feature
        category = "protection" if feature in ("antispam","link_filter","auto_mute","keyword_filter","raid_protection") else "welcome" if feature in ("welcome","verification","custom_welcome","service_cleanup") else "tools" if feature in ("rules","scheduled_posts","auto_reply") else "analytics"
        title, rows = category_menu(category, settings)
        await edit(chat_id, message_id, title + "\n\nTap a setting to switch it on or off. 👇", rows)
    elif data.startswith("verify:"):
        try: target = int(data.split(":")[1])
        except: target = -1
        if target != uid:
            await answer_callback(cb["id"], "This verification button belongs to another member.", True); return
        result = await tg("restrictChatMember", {"chat_id": chat_id, "user_id": uid,
            "permissions": {"can_send_messages": True, "can_send_audios": True,
                "can_send_documents": True, "can_send_photos": True, "can_send_videos": True,
                "can_send_video_notes": True, "can_send_voice_notes": True, "can_send_polls": True,
                "can_send_other_messages": True, "can_add_web_page_previews": True}})
        await db_set(f"verify:{chat_id}:{uid}", {"verified": True, "at": int(time.time())})
        await answer_callback(cb["id"], "You're verified. Welcome to the group! 🎉")
        await tg("sendMessage", {"chat_id": chat_id, "text": f"✅ <a href='tg://user?id={uid}'>Member</a> verified. Welcome!", "parse_mode":"HTML"})
    elif data == "rules:show":
        settings = await group_settings(chat_id)
        await send(chat_id, "📖 <b>GROUP RULES</b>\n\n" + escape_html(settings.get("rules_text", "Be respectful. No spam, scams or harassment.")))
    elif data == "rules:edit":
        await send(chat_id, "To set your rules, send this in your group:\n<code>/setrules Your rules</code>")
    elif data.startswith("buy:"):
        plan = data.split(":")[1]
        if plan not in ("pro", "business"): return
        if msg.get("chat", {}).get("type") not in ("group", "supergroup"):
            await answer_callback(cb["id"], "Open Premium Plans inside the group you want to upgrade.", True)
            return
        actor = await tg("getChatMember", {"chat_id": chat_id, "user_id": uid})
        if not actor.get("ok") or actor["result"].get("status") not in ("creator", "administrator"):
            await answer_callback(cb["id"], "Only a group owner or administrator can purchase group Premium.", True)
            return
        stars = int(os.getenv("PRO_STARS" if plan == "pro" else "BUSINESS_STARS", "250" if plan == "pro" else "500"))
        # Recurring Telegram Stars bot subscriptions must be exported as an
        # invoice link with createInvoiceLink, not sent with sendInvoice.
        invoice = await tg("createInvoiceLink", {
            "title": f"GROUPGUARD {plan.title()} Monthly",
            "description": f"30 days of GROUPGUARD {plan.title()} features for this group.",
            "payload": f"sub:{plan}:{chat_id}", "provider_token": "",
            "currency": "XTR", "prices": [{"label": f"{plan.title()} 30 days", "amount": stars}],
            "subscription_period": 2592000,
        })
        if invoice.get("ok") and invoice.get("result"):
            dm = await send(uid,
                f"👑 <b>GROUPGUARD {plan.upper()} SUBSCRIPTION</b>\n\n"
                f"Plan: <b>{plan.title()}</b>\nDuration: <b>30 days, recurring monthly</b>\n"
                f"Price: <b>{stars} Telegram Stars</b>\n\n"
                "Your purchase will activate Premium for the group you selected.",
                [[btn("⭐ Continue to secure Stars checkout", url=invoice["result"])],
                 [btn("💬 Support", url=SUPPORT_URL)]])
            if dm.get("ok"):
                await answer_callback(cb["id"], "I've sent your secure Stars checkout link privately. Open the bot chat.")
            else:
                await answer_callback(cb["id"], "Checkout link created, but I couldn't message you. Open the bot privately and send /start, then tap Subscribe again.", True)
        else:
            description = invoice.get("description", "Unknown Telegram error")
            await answer_callback(cb["id"], f"Stars checkout link failed: {description[:130]}", True)
    elif data == "premium:status":
        sub = await db_get(sub_key(chat_id), {})
        if await is_premium(chat_id, uid):
            if not subscription_active(sub): sub = await db_get(user_sub_key(uid), {})
            expiry = sub.get("expires_at", 0)
            status = "Active" if not expiry else time.strftime("%Y-%m-%d", time.gmtime(expiry))
            await send(chat_id, f"👑 <b>PREMIUM ACTIVE</b>\nPlan: {escape_html(sub.get('plan','Premium'))}\nExpiry: {status}")
        else:
            await send(chat_id, "Your group does not currently have an active premium subscription.",
                       [[btn("👑 View plans", "menu:premium")]])
    elif data.startswith("admin:"):
        if not await user_is_owner(uid):
            await answer_callback(cb["id"], "Owner access only.", True); return
        action = data.split(":")[1]
        if action == "home": await owner_panel(chat_id, message_id)
        elif action == "stats":
            users = await count_keys("user:"); groups = await count_keys("group:"); subs = await count_keys("sub:")
            await edit(chat_id, message_id, f"📊 <b>OWNER STATISTICS</b>\n\nUsers: {len(users)}\nGroups: {len(groups)}\nSubscription records: {len(subs)}",
                [[btn("⬅️ Owner panel", "admin:home")]])
        elif action == "broadcast": await send_broadcast_prompt(chat_id, uid)
        elif action == "broadcast_cancel":
            await db_set(pending_key(uid), {})
            await edit(chat_id, message_id, "Broadcast cancelled.", [[btn("⬅️ Owner panel", "admin:home")]])
        elif action in ("broadcast_users", "broadcast_groups"):
            pending = await db_get(pending_key(uid), {})
            body = pending.get("text", "")
            prefix = "user:" if action.endswith("users") else "group:"
            targets = await count_keys(prefix)
            ok = fail = 0
            for row in targets:
                target = (row.get("value") or {}).get("id")
                if not target: continue
                result = await send(target, "📢 <b>GROUPGUARD ANNOUNCEMENT</b>\n\n" + escape_html(body))
                if result.get("ok"): ok += 1
                else: fail += 1
                await __import__("asyncio").sleep(0.06)
            await db_set(pending_key(uid), {})
            await edit(chat_id, message_id, f"📣 <b>BROADCAST COMPLETE</b>\n\nDelivered: {ok}\nFailed: {fail}",
                [[btn("⬅️ Owner panel", "admin:home")]])
        elif action == "gift":
            await send(chat_id, "🎁 <b>GIFT PREMIUM</b>\n\nGift a person: <code>/giftpremium USER_ID DAYS</code>\nGift a group: add GROUPGUARD, then run <code>/groupid</code> and use <code>/grantpremium GROUP_ID DAYS</code>.")
        elif action == "directory":
            await send(chat_id, "Use /users and /groups to view registered accounts and groups.")
        elif action == "subs":
            subs = await count_keys("sub:")
            users_gifted = await count_keys("user_sub:")
            payments = await count_keys("payment:")
            await send(chat_id, f"👑 <b>SUBSCRIPTION OVERVIEW</b>\n\nGroup subscriptions: <b>{len(subs)}</b>\nGifted user records: <b>{len(users_gifted)}</b>\nRecorded Stars payments: <b>{len(payments)}</b>")
        elif action == "setup":
            await set_profile()
            await send(chat_id, "✅ Bot name, descriptions and command menu have been refreshed. Set the profile photo in @BotFather.")
    else:
        await answer_callback(cb["id"], "This menu action isn't available yet.")

@app.post("/webhook")
async def webhook(request: Request):
    if WEBHOOK_SECRET:
        supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if supplied != WEBHOOK_SECRET:
            raise HTTPException(status_code=403, detail="Invalid webhook secret")
    update = await request.json()
    try:
        if "message" in update:
            msg = update["message"]
            if "new_chat_members" in msg:
                await handle_new_members(msg)
            else:
                await handle_message(msg)
        elif "callback_query" in update:
            cb = update["callback_query"]
            await handle_callback(cb)
            await answer_callback(cb["id"])  # stops the button spinner
            await tap_effect(cb)
        elif "pre_checkout_query" in update:
            query = update["pre_checkout_query"]
            payload = query.get("invoice_payload", "")
            parts = payload.split(":")
            valid = len(parts) == 3 and parts[0] == "sub" and parts[1] in ("pro", "business")
            try:
                target_group = int(parts[2]) if valid else 0
            except (ValueError, IndexError):
                valid = False
                target_group = 0
            if valid:
                expected = int(os.getenv("PRO_STARS" if parts[1] == "pro" else "BUSINESS_STARS", "250" if parts[1] == "pro" else "500"))
                valid = query.get("currency") == "XTR" and int(query.get("total_amount", 0)) == expected
            await tg("answerPreCheckoutQuery", {"pre_checkout_query_id": query["id"], "ok": bool(valid), **({} if valid else {"error_message": "This GROUPGUARD invoice is invalid or its price changed. Please create a new invoice."})})
        # Successful Stars payments arrive as message.successful_payment.
        if "message" in update and "successful_payment" in update["message"]:
            payment = update["message"]["successful_payment"]
            payload = payment.get("invoice_payload", "")
            parts = payload.split(":")
            if len(parts) == 3 and parts[0] == "sub":
                plan, target = parts[1], int(parts[2])
                expiry = payment.get("subscription_expiration_date", int(time.time()) + 30*86400)
                saved = await db_set(sub_key(target), {"active": True, "plan": plan,
                    "expires_at": expiry, "telegram_payment_charge_id": payment.get("telegram_payment_charge_id"),
                    "provider_payment_charge_id": payment.get("provider_payment_charge_id"),
                    "is_recurring": payment.get("is_recurring", False),
                    "last_payment_at": int(time.time()), "currency": payment.get("currency", "XTR"),
                    "total_amount": payment.get("total_amount", 0)})
                await db_set(f"payment:{payment.get('telegram_payment_charge_id', int(time.time()))}", {
                    "user_id": update["message"].get("from", {}).get("id"), "group_id": target,
                    "plan": plan, "currency": payment.get("currency", "XTR"),
                    "total_amount": payment.get("total_amount", 0), "paid_at": int(time.time()),
                    "telegram_payment_charge_id": payment.get("telegram_payment_charge_id")})
                if not saved:
                    log.critical("Payment received but subscription persistence failed for group %s", target)
                    await send(OWNER_ID, f"🚨 Payment received but subscription save failed. Group: <code>{target}</code>. Check Supabase immediately.")
                    return {"ok": True}
                await send(update["message"]["chat"]["id"],
                    f"🎉 <b>GROUPGUARD {plan.upper()} ACTIVATED!</b>\n\nYour group now has access to its premium features.")
    except Exception:
        log.exception("Update handling failed")
    return {"ok": True}

@app.get("/")
async def root():
    return {"service": "GROUPGUARD", "status": "online", "version": "1.0.0"}

@app.get("/health")
async def health():
    return {"ok": True, "database_configured": bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY),
            "owner_configured": OWNER_ID != 0, "bot_token_configured": bool(BOT_TOKEN)}
