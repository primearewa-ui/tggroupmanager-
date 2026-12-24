import os
import json
import time
import logging
import re
from datetime import datetime, timezone
from typing import Any
from fastapi import FastAPI, Request, HTTPException
import httpx

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("groupguard")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or "0")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/").removesuffix("/rest/v1")
# Prefer the service-role key. SUPABASE_KEY is supported as a legacy alias,
# but it must contain the service-role key (not the public anon key).
SUPABASE_SERVICE_ROLE_KEY = (
    os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    or os.getenv("SUPABASE_KEY", "").strip()
)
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
    "motion_effects": False,
}
PREMIUM_FEATURES = {
    "auto_mute", "scheduled_posts", "advanced_analytics",
    "custom_welcome", "keyword_filter", "raid_protection", "auto_reply", "motion_effects"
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
    "motion_effects": "GROUPGUARD Motion Effects ✨",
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

DB_ERROR = ""  # last database error, shown to the owner

def db_headers(extra=None):
    headers = {"apikey": SUPABASE_SERVICE_ROLE_KEY, **(extra or {})}
    # Old-style (JWT) keys also need Authorization; new sb_secret_ keys must not use it
    if SUPABASE_SERVICE_ROLE_KEY.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {SUPABASE_SERVICE_ROLE_KEY}"
    return headers

async def db_get(key: str, default=None):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        return default
    headers = db_headers()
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
    global DB_ERROR
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        DB_ERROR = "SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY is missing in Vercel."
        log.error("Database is not configured; cannot persist %s", key)
        return False
    headers = db_headers({"Content-Type": "application/json",
                          "Prefer": "resolution=merge-duplicates,return=minimal"})
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                f"{SUPABASE_URL}/rest/v1/app_data?on_conflict=key",
                headers=headers,
                json={"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
            )
            if r.is_error:
                # Supabase returns useful PostgREST codes (e.g. missing table,
                # missing unique constraint, RLS/permission denied). Log them
                # without ever logging the API key.
                log.error("Supabase write failed for %s: HTTP %s: %s",
                          key, r.status_code, r.text[:1200])
                DB_ERROR = f"HTTP {r.status_code}: {r.text[:300]}"
                return False
        return True
    except Exception as e:
        log.exception("Database write failed for %s: %s", key, e)
        DB_ERROR = f"Connection failed ({type(e).__name__}). Check SUPABASE_URL."
        return False

def user_key(user_id): return f"user:{user_id}"
def group_key(chat_id): return f"group:{chat_id}"
def sub_key(chat_id): return f"sub:{chat_id}"
def user_sub_key(user_id): return f"user_sub:{user_id}"
def payment_key(charge_id): return f"payment:{charge_id}"
def pending_key(user_id): return f"pending:{user_id}"

async def remember_user(user):
    if not user or not user.get("id"): return
    key = user_key(user["id"])
    old = await db_get(key, {})
    old.update({
        "id": user["id"], "first_name": user.get("first_name", ""),
        "username": user.get("username", ""), "last_seen": int(time.time()), "first_seen": old.get("first_seen", int(time.time()))
    })
    await db_set(key, old)

async def remember_group(chat):
    if not chat or chat.get("type") not in ("group", "supergroup"): return
    key = group_key(chat["id"])
    old = await db_get(key, {})
    old.update({"id": chat["id"], "title": chat.get("title", ""),
                "type": chat.get("type"), "last_seen": int(time.time()), "first_seen": old.get("first_seen", int(time.time()))})
    await db_set(key, old)

async def group_settings(chat_id):
    settings = await db_get(f"settings:{chat_id}", {})
    merged = dict(FREE_DEFAULTS)
    merged.update(settings or {})
    return merged

async def save_settings(chat_id, settings):
    return await db_set(f"settings:{chat_id}", settings)

def entitlement_active(record):
    return bool(record and record.get("active") and
                (record.get("expires_at", 0) == 0 or record.get("expires_at", 0) > time.time()))

async def is_user_premium(user_id):
    return entitlement_active(await db_get(user_sub_key(user_id), {}))

async def is_premium(chat_id, user_id=None):
    """A group is covered by its own subscription or an admin's claimed user gift."""
    if entitlement_active(await db_get(sub_key(chat_id), {})):
        return True
    settings = await db_get(f"settings:{chat_id}", {})
    sponsor = (settings or {}).get("premium_sponsor_user_id")
    if sponsor and await is_user_premium(sponsor):
        return True
    return bool(user_id and await is_user_premium(user_id))

async def user_is_owner(user_id):
    return OWNER_ID != 0 and int(user_id) == OWNER_ID

def inline(rows):
    return {"inline_keyboard": rows}

def btn(text, data=None, url=None):
    if url: return {"text": text, "url": url}
    return {"text": text, "callback_data": data}

FIRE = "5104841245755180586"

async def fire_turn(chat_id):
    # True on every second message or tap in a private chat (effects don't work in groups)
    if int(chat_id) <= 0: return False
    key = f"fx:{chat_id}"
    n = (await db_get(key, {})).get("n", 0) + 1
    await db_set(key, {"n": n})
    return n % 2 == 0

async def send(chat_id, text, keyboard=None, **extra):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if keyboard: payload["reply_markup"] = inline(keyboard)
    payload.update(extra)
    if await fire_turn(chat_id):
        result = await tg("sendMessage", {**payload, "message_effect_id": FIRE})
        if result.get("ok"): return result
    return await tg("sendMessage", payload)

async def edit(chat_id, message_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
               "parse_mode": "HTML", "disable_web_page_preview": True}
    if keyboard: payload["reply_markup"] = inline(keyboard)
    if await fire_turn(chat_id):
        # Effects only work on new messages, so send this screen as a new one
        new = {k: v for k, v in payload.items() if k != "message_id"}
        result = await tg("sendMessage", {**new, "message_effect_id": FIRE})
        if result.get("ok"): return result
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
        [btn("🛡️ Shield Score ⚡", "shield:scan")],
    ]
    if owner:
        rows.append([btn("👑 Owner Control Center", "admin:home")])
    if CHANNEL_URL:
        rows.append([btn("📢 Official Channel", url=CHANNEL_URL)])
    return rows

def category_menu(category, settings):
    categories = {
        "protection": ["antispam", "link_filter", "auto_mute", "keyword_filter", "raid_protection"],
        "welcome": ["welcome", "verification", "custom_welcome", "motion_effects", "service_cleanup"],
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
        {"command": "id", "description": "Show this chat ID"},
        {"command": "motion", "description": "Enable or disable Premium animations"},
        {"command": "setmotion", "description": "Set animation by replying to a GIF or sticker"},
        {"command": "clearmotion", "description": "Remove the group animation"},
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
        "📈 Track audience growth, paying groups and Stars income.\n"
        "📣 Broadcast announcements.\n"
        "🎁 Gift Premium to a user or activate it for a group.\n"
        "🧰 Review payments, renewals and bot activity.\n\n"
        "<b>Owner commands</b>\n"
        "<code>/stats</code> — revenue and growth overview\n"
        "<code>/giftpremium USER_ID DAYS</code> — gift a person\n"
        "<code>/grantpremium GROUP_ID DAYS</code> — gift a group\n"
        "<code>/claimpremium</code> — link your user gift to a group\n"
        "<code>/revokeuser USER_ID</code> — revoke user gift\n"
        "<code>/revokegroup GROUP_ID</code> — revoke group access\n"
        "<code>/broadcast</code> — send an announcement\n"
        "<code>/users</code> / <code>/groups</code> — directories"
    )
    keyboard = [
        [btn("📊 Business Dashboard", "admin:stats"), btn("💰 Revenue & Payments", "admin:subs")],
        [btn("🎁 Gift Premium", "admin:gift"), btn("👥 Users & Groups", "admin:directory")],
        [btn("📣 Broadcast", "admin:broadcast"), btn("⚙️ Bot Setup", "admin:setup")],
        [btn("⬅️ Main menu", "menu:home")]
    ]
    if message_id: return await edit(chat_id, message_id, text, keyboard)
    return await send(chat_id, text, keyboard)

async def count_keys(prefix):
    # Supabase REST can return keys with a prefix. Used only for owner reports.
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY: return []
    headers = db_headers()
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

async def shield(chat_id, user_id, upgrade=False):
    if int(chat_id) >= 0:
        await send(chat_id, "🛡️ Add me to your group as admin, then send /shield there."); return
    actor = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
    if actor.get("result", {}).get("status") not in ("creator", "administrator"):
        await send(chat_id, "Only a group admin can use Shield."); return
    settings = await group_settings(chat_id)
    premium = await is_premium(chat_id, user_id)
    if upgrade:
        if not premium:
            await premium_menu(chat_id); return
        for name in ("verification", "antispam", "link_filter", "auto_mute"):
            settings[name] = True
        # Lets a gifted admin's Premium cover this group during moderation
        if await is_user_premium(user_id):
            settings["premium_sponsor_user_id"] = user_id
        await save_settings(chat_id, settings)
    me = await tg("getMe")
    rights = (await tg("getChatMember", {"chat_id": chat_id, "user_id": me["result"]["id"]})).get("result", {})
    checks = [("Delete messages permission", rights.get("can_delete_messages")),
              ("Restrict members permission", rights.get("can_restrict_members")),
              ("Member verification", settings.get("verification")),
              ("Anti-spam", settings.get("antispam")),
              ("Link filter", settings.get("link_filter")),
              ("Auto-mute spammers 👑", settings.get("auto_mute") and premium)]
    score = round(100 * sum(bool(ok) for _, ok in checks) / len(checks))
    bar = "🟩" * (score // 10) + "⬜" * (10 - score // 10)
    lines = "\n".join(f"{'✅' if ok else '❌'} {name}" for name, ok in checks)
    await send(chat_id, f"🛡️ <b>SHIELD SCORE: {score}/100</b>\n{bar}\n\n{lines}",
               [[btn("⚡ Max Protection 👑", "shield:max")], [btn("🔄 Scan again", "shield:scan")]])

async def handle_message(message):
    chat = message.get("chat", {})
    user = message.get("from", {})
    chat_id = chat.get("id")
    user_id = user.get("id")
    text = message.get("text", "") or ""
    if user_id: await remember_user(user)
    if chat.get("type") in ("group", "supergroup"): await remember_group(chat)
    if not text:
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
        await send_home(chat_id, user)
    elif command == "/help":
        await send(chat_id,
            "📖 <b>GROUPGUARD HELP</b>\n\n"
            "Add me to your group and promote me to administrator. Then use /setup in the group.\n\n"
            "Use /menu for feature categories, /premium for plans, /rules to view rules, and /id for chat ID.\n\n"
            "Free verification is included for every group. For help, contact support.",
            [[btn("💬 Support", url=SUPPORT_URL), btn("⬅️ Menu", "menu:home")]])
    elif command == "/shield":
        await shield(chat_id, user_id)
    elif command == "/premium":
        await premium_menu(chat_id)
    elif command == "/id":
        await send(chat_id, f"🆔 Chat ID: <code>{chat_id}</code>\nUser ID: <code>{user_id}</code>")
    elif command == "/motion":
        if chat.get("type") not in ("group", "supergroup"):
            await send(chat_id, "Run /motion inside the group you want to configure."); return
        member = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        if not member.get("ok") or member["result"].get("status") not in ("creator", "administrator"):
            await send(chat_id, "Only group admins can change Motion Effects."); return
        if not await is_premium(chat_id, user_id):
            await send(chat_id, "✨ <b>GROUPGUARD Motion Effects</b> is a Premium feature. Upgrade the group to use animated welcome and verification media.", [[btn("👑 View Premium", "menu:premium")]]); return
        settings = await group_settings(chat_id)
        if await is_user_premium(user_id):
            settings["premium_sponsor_user_id"] = user_id
        if args and args[0].lower() in ("on", "off"):
            settings["motion_effects"] = args[0].lower() == "on"
            await save_settings(chat_id, settings)
        state = "ON 🟢" if settings.get("motion_effects") else "OFF ⚫"
        await send(chat_id, f"✨ <b>GROUPGUARD Motion Effects</b>\nStatus: <b>{state}</b>\n\nUse /motion on or /motion off. To set a GIF or animated sticker, reply to it with /setmotion. Use /clearmotion to remove it.")
    elif command == "/setmotion":
        if chat.get("type") not in ("group", "supergroup") or not message.get("reply_to_message"):
            await send(chat_id, "Reply to a GIF or animated sticker with /setmotion."); return
        member = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        if not member.get("ok") or member["result"].get("status") not in ("creator", "administrator"):
            await send(chat_id, "Only group admins can set the group animation."); return
        if not await is_premium(chat_id, user_id):
            await send(chat_id, "👑 Setting a custom animation requires Premium.", [[btn("View Premium", "menu:premium")]]); return
        source = message["reply_to_message"]
        media = None
        if source.get("animation"):
            media = {"type": "animation", "file_id": source["animation"]["file_id"]}
        elif source.get("sticker") and (source["sticker"].get("is_animated") or source["sticker"].get("is_video")):
            media = {"type": "sticker", "file_id": source["sticker"]["file_id"]}
        if not media:
            await send(chat_id, "That message is not a supported GIF or animated/video sticker. Reply to a GIF or animated sticker and try again."); return
        settings = await group_settings(chat_id)
        if await is_user_premium(user_id):
            settings["premium_sponsor_user_id"] = user_id
        settings["motion_media"] = media
        settings["motion_effects"] = True
        await save_settings(chat_id, settings)
        await send(chat_id, "✨ Animation saved and Motion Effects enabled. I'll use it for new-member welcomes and verification celebrations.")
    elif command == "/clearmotion":
        if chat.get("type") not in ("group", "supergroup"):
            await send(chat_id, "Run /clearmotion inside your group."); return
        member = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        if not member.get("ok") or member["result"].get("status") not in ("creator", "administrator"):
            await send(chat_id, "Only group admins can remove the animation."); return
        settings = await group_settings(chat_id)
        settings.pop("motion_media", None)
        await save_settings(chat_id, settings)
        await send(chat_id, "🧹 Group animation removed. Your welcome message and verification remain active.")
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
        users = await count_keys("user:"); groups = await count_keys("group:")
        subs = await count_keys("sub:"); user_subs = await count_keys("user_sub:")
        payments = await count_keys("payment:")
        now = int(time.time())
        active_group = sum(1 for x in subs if entitlement_active(x.get("value") or {}))
        active_user = sum(1 for x in user_subs if entitlement_active(x.get("value") or {}))
        stars = sum(int((x.get("value") or {}).get("total_amount", 0) or 0) for x in payments)
        month_start = now - 30 * 86400
        recent_payments = [x for x in payments if int((x.get("value") or {}).get("paid_at", 0) or 0) >= month_start]
        new_users_30d = sum(1 for x in users if int((x.get("value") or {}).get("first_seen", 0) or 0) >= month_start)
        new_groups_30d = sum(1 for x in groups if int((x.get("value") or {}).get("first_seen", 0) or 0) >= month_start)
        recent_stars = sum(int((x.get("value") or {}).get("total_amount", 0) or 0) for x in recent_payments)
        await send(chat_id, f"📊 <b>GROUPGUARD BUSINESS DASHBOARD</b>\n\n👤 Registered users: <b>{len(users)}</b>\n👥 Groups reached: <b>{len(groups)}</b>\n👑 Active group subscriptions: <b>{active_group}</b>\n🎁 Active user gifts: <b>{active_user}</b>\n\n💰 Lifetime Stars received: <b>{stars:,} XTR</b>\n📅 Last 30 days: <b>{recent_stars:,} XTR</b> ({len(recent_payments)} payments)\n📈 New users in 30 days: <b>{new_users_30d}</b>\n📈 New groups in 30 days: <b>{new_groups_30d}</b>\n🧾 Successful payments recorded: <b>{len(payments)}</b>\n\n<i>Gifted access is shown separately and is not counted as sales.</i>")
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
            await send(chat_id, f"Usage: <code>{usage}</code>"); return
        try:
            target, days = int(args[0]), int(args[1])
            if days < 1 or days > 3650: raise ValueError("days out of range")
            key = user_sub_key(target) if command == "/giftpremium" else sub_key(target)
            kind = "user" if command == "/giftpremium" else "group"
            old = await db_get(key, {})
            base = max(int(old.get("expires_at", 0) or 0), int(time.time()))
            expiry = base + days * 86400
            saved = await db_set(key, {"active": True, "plan": "gifted", "expires_at": expiry,
                "gifted_by": user_id, "gifted_at": int(time.time()), "gift_type": kind})
            if not saved:
                await send(chat_id, "❌ Could not save the gift. Check the Supabase connection and try again.\n\nReason: " + DB_ERROR.replace("&", "&amp;").replace("<", "&lt;")); return
            await send(chat_id, f"🎁 <b>PREMIUM GIFT ACTIVATED</b>\n\nType: {kind.title()}\nID: <code>{target}</code>\nDuration added: {days} days\nExpiry: <b>{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(expiry))}</b>")
            if kind == "user":
                await send(target, f"🎁 <b>YOU'VE RECEIVED GROUPGUARD PREMIUM!</b>\n\nYour personal Premium access is active until {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(expiry))}.")
            else:
                await send(target, f"🎁 <b>GROUPGUARD PREMIUM ACTIVATED FOR THIS GROUP!</b>\n\nAccess is active until {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(expiry))}.")
        except Exception:
            await send(chat_id, "Please provide a valid numeric Telegram ID and a duration from 1 to 3650 days.")
    elif command == "/claimpremium":
        if chat.get("type") not in ("group", "supergroup"):
            await send(chat_id, "Run /claimpremium inside the group you want to cover."); return
        actor = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        if not actor.get("ok") or actor["result"].get("status") not in ("creator", "administrator"):
            await send(chat_id, "Only a group owner or administrator can claim a personal Premium gift for this group."); return
        if not await is_user_premium(user_id):
            await send(chat_id, "You do not have an active personal Premium gift. Ask the GROUPGUARD owner to gift you with /giftpremium USER_ID DAYS."); return
        settings = await group_settings(chat_id)
        settings["premium_sponsor_user_id"] = user_id
        await save_settings(chat_id, settings)
        await send(chat_id, "👑 <b>PERSONAL PREMIUM LINKED TO THIS GROUP</b>\n\nYour active personal gift now unlocks Premium features in this group while your gift remains active.")
    elif command in ("/revokeuser", "/revokegroup"):
        if not await user_is_owner(user_id): return
        if not args:
            await send(chat_id, f"Usage: <code>{command} ID</code>"); return
        try:
            target = int(args[0]); key = user_sub_key(target) if command == "/revokeuser" else sub_key(target)
            await db_set(key, {"active": False, "expires_at": int(time.time()), "revoked_by": user_id, "revoked_at": int(time.time())})
            await send(chat_id, f"✅ Premium access revoked for <code>{target}</code>.")
        except Exception:
            await send(chat_id, "Please provide a valid numeric Telegram ID.")
    elif chat.get("type") in ("group", "supergroup"):
        await moderate_message(message)

async def moderate_message(message):
    chat = message["chat"]
    user = message.get("from", {})
    chat_id, user_id = chat["id"], user.get("id")
    if not user_id or user.get("is_bot"): return
    settings = await group_settings(chat_id)
    member = await tg("getChatMember", {"chat_id": chat_id, "user_id": user_id})
    if member.get("ok") and member["result"].get("status") in ("creator", "administrator"):
        return
    text = message.get("text", "") or message.get("caption", "") or ""
    if settings.get("link_filter") and re.search(r"(https?://|t\.me/|www\.)", text, re.I):
        await tg("deleteMessage", {"chat_id": chat_id, "message_id": message["message_id"]})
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
            if settings.get("auto_mute") and await is_premium(chat_id):
                await tg("restrictChatMember", {"chat_id": chat_id, "user_id": user_id,
                    "permissions": {"can_send_messages": False}, "until_date": now + 300})
            return
    if settings.get("keyword_filter") and await is_premium(chat_id):
        words = settings.get("blocked_words", [])
        if any(w.lower() in text.lower() for w in words):
            await tg("deleteMessage", {"chat_id": chat_id, "message_id": message["message_id"]})

async def send_motion(chat_id, settings):
    if not settings.get("motion_effects") or not settings.get("motion_media"):
        return
    media = settings["motion_media"]
    method = "sendAnimation" if media.get("type") == "animation" else "sendSticker"
    field = "animation" if method == "sendAnimation" else "sticker"
    await tg(method, {"chat_id": chat_id, field: media.get("file_id")})

async def handle_new_members(message):
    chat = message["chat"]
    await remember_group(chat)
    settings = await group_settings(chat["id"])
    for member in message.get("new_chat_members", []):
        await remember_user(member)
        if member.get("is_bot") and member.get("username", "").lower() == BOT_USERNAME.lower():
            await send(chat["id"], "👑 <b>GROUPGUARD IS READY</b>\n\nThanks for adding me! Promote me to administrator, then a group admin can run /setup.")
            continue
        if settings.get("welcome", True):
            name = escape_html(member.get("first_name", "there"))
            welcome = settings.get("welcome_text", f"👋 Welcome, <b>{{name}}</b>! Please read the group rules and enjoy your stay.")
            welcome = welcome.replace("{name}", name)
            await send(chat["id"], welcome,
                [[btn("📖 Read group rules", "rules:show")],
                 [btn("✅ Verify I'm human", f"verify:{member['id']}")]] if settings.get("verification", True) else [[btn("📖 Group rules", "rules:show")]])
            if await is_premium(chat["id"]):
                await send_motion(chat["id"], settings)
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
        # A personally gifted admin can sponsor the group so scheduled/automatic
        # features continue to run when that admin is not online.
        if feature in PREMIUM_FEATURES and await is_user_premium(uid):
            settings["premium_sponsor_user_id"] = uid
        settings[feature] = not settings.get(feature, FREE_DEFAULTS.get(feature, False))
        await save_settings(chat_id, settings)
        await answer_callback(cb["id"], f"{FEATURE_LABELS.get(feature, feature)} {'enabled' if settings[feature] else 'disabled'}")
        # Re-render the category containing this feature
        category = "protection" if feature in ("antispam","link_filter","auto_mute","keyword_filter","raid_protection") else "welcome" if feature in ("welcome","verification","custom_welcome","motion_effects","service_cleanup") else "tools" if feature in ("rules","scheduled_posts","auto_reply") else "analytics"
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
        settings = await group_settings(chat_id)
        if await is_premium(chat_id):
            await send_motion(chat_id, settings)
    elif data == "rules:show":
        settings = await group_settings(chat_id)
        await send(chat_id, "📖 <b>GROUP RULES</b>\n\n" + escape_html(settings.get("rules_text", "Be respectful. No spam, scams or harassment.")))
    elif data == "rules:edit":
        await send(chat_id, "To customise rules, set <code>rules_text</code> in the group's settings record in the database. A guided editor will be added in the next iteration.")
    elif data.startswith("shield:"):
        await shield(chat_id, uid, data == "shield:max")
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
        # Recurring Stars subscriptions must be created as an invoice link
        result = await tg("createInvoiceLink", {
            "title": f"GROUPGUARD {plan.title()}",
            "description": f"Monthly {plan.title()} features for this group.",
            "payload": f"sub:{plan}:{chat_id}", "currency": "XTR",
            "prices": [{"label": f"{plan.title()} 30 days", "amount": stars}],
            "subscription_period": 2592000,
        })
        if not result.get("ok"):
            reason = result.get("description", "unknown error")
            await answer_callback(cb["id"], f"Checkout failed: {reason}", True)
            return
        text = f"👑 <b>GROUPGUARD {plan.upper()}</b>\n{stars} ⭐ every 30 days, until cancelled.\nActivates this group."
        pay = [[btn(f"⭐ Pay {stars} Stars", url=result["result"])]]
        if (await send(uid, text, pay)).get("ok"):
            await answer_callback(cb["id"], "Checkout sent to your private chat with me.")
        else:
            await send(chat_id, text, pay)
            await answer_callback(cb["id"])
    elif data == "premium:status":
        sub = await db_get(sub_key(chat_id), {})
        if await is_premium(chat_id):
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
            users = await count_keys("user:"); groups = await count_keys("group:")
            subs = await count_keys("sub:"); gifts = await count_keys("user_sub:"); payments = await count_keys("payment:")
            active = sum(1 for x in subs if entitlement_active(x.get("value") or {}))
            stars = sum(int((x.get("value") or {}).get("total_amount", 0) or 0) for x in payments)
            await edit(chat_id, message_id, f"📊 <b>BUSINESS DASHBOARD</b>\n\n👤 Users reached: <b>{len(users)}</b>\n👥 Groups reached: <b>{len(groups)}</b>\n👑 Active paid/gifted groups: <b>{active}</b>\n🎁 User gift records: <b>{len(gifts)}</b>\n💰 Lifetime Stars: <b>{stars:,} XTR</b>\n🧾 Payment records: <b>{len(payments)}</b>",
                [[btn("💰 Revenue details", "admin:subs")], [btn("⬅️ Owner panel", "admin:home")]])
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
            await send(chat_id, "🎁 <b>PREMIUM GIFT MANAGER</b>\n\nGift a person: <code>/giftpremium USER_ID DAYS</code>\nActivate a group: <code>/grantpremium GROUP_ID DAYS</code>\nRevoke a person: <code>/revokeuser USER_ID</code>\nRevoke a group: <code>/revokegroup GROUP_ID</code>\n\nA gift adds time to any existing active gift rather than accidentally shortening it.")
        elif action == "directory":
            await send(chat_id, "Use /users and /groups to view registered accounts and groups.")
        elif action == "subs":
            payments = await count_keys("payment:")
            total = sum(int((x.get("value") or {}).get("total_amount", 0) or 0) for x in payments)
            lines = []
            for row in sorted(payments, key=lambda x: int((x.get("value") or {}).get("paid_at", 0) or 0), reverse=True)[:12]:
                v = row.get("value") or {}
                stamp = time.strftime("%Y-%m-%d", time.gmtime(int(v.get("paid_at", 0) or 0)))
                lines.append(f"• {stamp} — <b>{int(v.get('total_amount',0) or 0)} XTR</b> — {escape_html(v.get('plan','Premium'))}")
            await send(chat_id, f"💰 <b>REVENUE & PAYMENT LEDGER</b>\n\nLifetime Stars: <b>{total:,} XTR</b>\nSuccessful payments: <b>{len(payments)}</b>\n\n" + ("\n".join(lines) if lines else "No successful payments recorded yet."))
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
            await handle_callback(update["callback_query"])
        elif "pre_checkout_query" in update:
            await tg("answerPreCheckoutQuery", {"pre_checkout_query_id": update["pre_checkout_query"]["id"], "ok": True})
        elif "message" in update and "successful_payment" in update["message"]:
            pass
        # Successful payments arrive as ordinary message updates.
        if "message" in update and "successful_payment" in update["message"]:
            payment = update["message"]["successful_payment"]
            payload = payment.get("invoice_payload", "")
            parts = payload.split(":")
            charge_id = payment.get("telegram_payment_charge_id") or payment.get("provider_payment_charge_id") or f"{payload}:{payment.get('total_amount')}:{update['message'].get('date')}"
            ledger_key = payment_key(charge_id)
            if not await db_get(ledger_key, None) and len(parts) == 3 and parts[0] == "sub":
                plan, target = parts[1], int(parts[2])
                expiry = payment.get("subscription_expiration_date", int(time.time()) + 30*86400)
                saved = await db_set(sub_key(target), {"active": True, "plan": plan,
                    "expires_at": expiry, "telegram_payment_charge_id": charge_id,
                    "is_recurring": payment.get("is_recurring", False), "last_paid_at": int(time.time())})
                if saved:
                    await db_set(ledger_key, {"charge_id": charge_id, "plan": plan, "target_group_id": target,
                        "total_amount": int(payment.get("total_amount", 0) or 0), "currency": payment.get("currency", "XTR"),
                        "paid_at": int(time.time()), "telegram_user_id": update["message"].get("from", {}).get("id"),
                        "subscription_expiration_date": expiry})
                    await send(update["message"]["chat"]["id"],
                        f"🎉 <b>GROUPGUARD {plan.upper()} ACTIVATED!</b>\n\nYour group now has access to its Premium features.")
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

@app.on_event("startup")
async def startup():
    if BOT_TOKEN:
        await set_profile()
