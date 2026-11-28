# -*- coding: utf-8 -*-
"""
D3MVRBOT - بوت تحميل يوتيوب + زخرفة + خطوط + بحث تلقائي
التحميل بيتم في الذاكرة (RAM) عن طريق ffmpeg وبيتبعت لتليجرام مباشرة،
ومفيش أي فيديو أو صوت بيتكتب على تخزين الموبايل.
"""
import asyncio
import html
import io
import json
import os
import re
import string
import subprocess
import time
from collections import defaultdict

import yt_dlp
from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, InputFile,
                      ReplyKeyboardMarkup, Update)
from telegram.constants import ParseMode
from telegram.ext import (ApplicationBuilder, CallbackQueryHandler,
                          CommandHandler, ContextTypes, MessageHandler, filters)

# ───────────────────────── الإعدادات ─────────────────────────
# التوكن بيتقرا من متغير بيئة BOT_TOKEN (مش مكتوب في الكود عشان ما يتسرّبش)
BOT_TOKEN = os.environ.get("BOT_TOKEN") or input("🔑 ألصق توكن البوت: ").strip()
OWNER_ID = 6413050201
DEFAULT_OWNER_USERNAME = "@just_3MVR"   # قيمة مبدئية بس - بتتغير من لوحة التحكم
USER_COOLDOWN = 5                    # ثواني بين كل رسالتين
MAX_BYTES = 49 * 1024 * 1024         # حد تليجرام للبوتات ~50MB
MAX_PARALLEL_DOWNLOADS = 2           # حماية للرام في الموبايل

DATA_FILE = "data.json"              # ملف صغير جداً للإعدادات فقط (مش فيديوهات)

DEFAULT_WELCOME = (
    "🎬 أهلاً بيك في بوت التحميل الخرافي! 🔥\n\n"
    "يسطا البوت ده هيحملك من يوتيوب بأي جودة تحبها 🚀\n\n"
    "📹 ابعت أي لينك يوتيوب\n"
    "🔍 أو اكتب اسم أي حاجة وهدورلك عليها تلقائي\n"
    "🎵 حمّل فيديو أو صوت (MP3 / WAV / ريكورد)\n"
    "✨ وفيه قسم زخرفة أسماء وخطوط\n\n"
    "👨‍💻 المطور والمالك: {CREATER_USERNAME}\n"
    "⚡️ استمتع بالتحميل السريع!"
)

# ───────────────────────── التخزين (إعدادات فقط) ─────────────────────────
def _load():
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

_db = _load()
ADMINS = set(_db.get("admins", [7868892935]))
banned_users = set(_db.get("banned", []))
FORCE_CHANNELS = list(_db.get("channels", []))      # فاضية افتراضياً - الإضافة من لوحة التحكم
WELCOME_MSG = {"text": _db.get("welcome", DEFAULT_WELCOME)}
OWNER_USER = {"name": _db.get("owner_username", DEFAULT_OWNER_USERNAME)}
known_users = set(_db.get("users", []))
stats = {"downloads": _db.get("downloads", 0)}

def save():
    data = {
        "admins": list(ADMINS), "banned": list(banned_users),
        "channels": FORCE_CHANNELS, "welcome": WELCOME_MSG["text"],
        "owner_username": OWNER_USER["name"],
        "users": list(known_users), "downloads": stats["downloads"],
    }
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

def owner_tag():
    return OWNER_USER["name"]

def welcome_text():
    return WELCOME_MSG["text"].replace("{CREATER_USERNAME}", owner_tag())

BAD_WORDS = ["sex", "porn", "xnxx", "xxx", "اباحي", "جنس", "سكس", "نيك", "عاهرة"]
last_message_time = defaultdict(float)
bot_active = True
busy_users = set()
download_sem = None   # بيتعمل جوه الـ event loop

# ───────────────────────── أدوات عامة ─────────────────────────
def is_owner(uid): return uid == OWNER_ID
def is_admin(uid): return uid == OWNER_ID or uid in ADMINS

def anti_spam(uid):
    now = time.time()
    if now - last_message_time[uid] < USER_COOLDOWN:
        return False
    last_message_time[uid] = now
    return True

def is_youtube_link(text):
    return bool(re.search(r"(youtube\.com|youtu\.be)", text))

def contains_bad_words(text):
    t = text.lower()
    return any(w in t for w in BAD_WORDS)

def fmt_size(b):
    return f"{b / 1048576:.1f}MB" if b else "؟"

def fmt_dur(s):
    s = int(s or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"

def q_label(h):
    if h >= 4320: return "8K"
    if h >= 2160: return "4K"
    if h >= 1440: return "2K"
    return f"{h}p"

def safe_name(t):
    return re.sub(r'[\\/*?:"<>|\n\r]', "", t).strip()[:60] or "file"

async def check_subscription(bot, user_id):
    if is_admin(user_id) or not FORCE_CHANNELS:
        return True
    for ch in FORCE_CHANNELS:
        try:
            m = await bot.get_chat_member(ch, user_id)
            if m.status in ("left", "kicked"):
                return False
        except Exception as e:
            print(f"⚠️ تعذر فحص الاشتراك في {ch}: {e} (تأكد إن البوت أدمن في القناة)")
    return True

async def force_subscribe_msg(msg):
    buttons = [[InlineKeyboardButton(f"📢 {ch}", url=f"https://t.me/{ch[1:]}")] for ch in FORCE_CHANNELS]
    buttons.append([InlineKeyboardButton("✅ تحققت من الاشتراك", callback_data="check_sub")])
    await msg.reply_text(
        "🔒 عشان تستخدم البوت لازم تشترك في القنوات دي:\n\n"
        + "\n".join(f"• {ch}" for ch in FORCE_CHANNELS)
        + "\n\n⚠️ بعد الاشتراك اضغط على الزر تحت 👇",
        reply_markup=InlineKeyboardMarkup(buttons))

def main_keyboard(uid):
    rows = [["🚀 ابدأ التحميل", "🔍 بحث"], ["✨ الزخرفة والخطوط"]]
    if is_admin(uid):
        rows.append(["🛠 لوحة التحكم"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

async def register(update, context):
    user = update.effective_user
    if user.id in known_users:
        return
    known_users.add(user.id)
    save()
    username = f"@{user.username}" if user.username else "لا يوجد"
    try:
        await context.bot.send_message(
            OWNER_ID,
            f"🆕 مستخدم جديد انضم للبوت!\n\n👤 الاسم: {html.escape(user.full_name)}\n"
            f"🔖 اليوزر: {html.escape(username)}\n🆔 ID: <code>{user.id}</code>\n"
            f"📊 إجمالي المستخدمين: {len(known_users)}", parse_mode=ParseMode.HTML)
    except Exception:
        pass

async def resolve_id(bot, text):
    text = text.strip()
    if text.startswith("@"):
        return (await bot.get_chat(text)).id
    return int(text)

# ───────────────────────── الخطوط والزخرفة ─────────────────────────
def mk(up, low, dg=None, exc=None):
    m = {}
    for i in range(26):
        m[chr(65 + i)] = chr(up + i)
        m[chr(97 + i)] = chr(low + i)
    if dg:
        for i in range(10):
            m[str(i)] = chr(dg + i)
    if exc:
        m.update(exc)
    return m

def ci(m):  # يخلي الماب يشتغل على الحروف الكبيرة والصغيرة
    return {**m, **{k.upper(): v for k, v in m.items()}}

def conv(t, m):
    return "".join(m.get(c, c) for c in t)

def comb(t, ch):
    return "".join(c if c.isspace() else c + ch for c in t)

L = string.ascii_lowercase
BOLD = mk(0x1D400, 0x1D41A, 0x1D7CE)
ITAL = mk(0x1D434, 0x1D44E, None, {"h": "ℎ"})
BI = mk(0x1D468, 0x1D482, 0x1D7CE)
SCRIPT = mk(0x1D49C, 0x1D4B6, None, {"B": "ℬ", "E": "ℰ", "F": "ℱ", "H": "ℋ", "I": "ℐ", "L": "ℒ",
                                      "M": "ℳ", "R": "ℛ", "e": "ℯ", "g": "ℊ", "o": "ℴ"})
BSCRIPT = mk(0x1D4D0, 0x1D4EA, 0x1D7CE)
FRAK = mk(0x1D504, 0x1D51E, None, {"C": "ℭ", "H": "ℌ", "I": "ℑ", "R": "ℜ", "Z": "ℨ"})
BFRAK = mk(0x1D56C, 0x1D586, 0x1D7CE)
DOUBLE = mk(0x1D538, 0x1D552, 0x1D7D8, {"C": "ℂ", "H": "ℍ", "N": "ℕ", "P": "ℙ", "Q": "ℚ", "R": "ℝ", "Z": "ℤ"})
SANS = mk(0x1D5A0, 0x1D5BA, 0x1D7E2)
SANSB = mk(0x1D5D4, 0x1D5EE, 0x1D7EC)
SANSI = mk(0x1D608, 0x1D622, 0x1D7E2)
SANSBI = mk(0x1D63C, 0x1D656, 0x1D7EC)
MONO = mk(0x1D670, 0x1D68A, 0x1D7F6)
FULL = mk(0xFF21, 0xFF41, 0xFF10)
CIRC = mk(0x24B6, 0x24D0)
CIRC.update({"0": "⓪", **{str(i): chr(0x2460 + i - 1) for i in range(1, 10)}})
NEGCIRC = mk(0x1F150, 0x1F150)
SQ = mk(0x1F130, 0x1F130)
NSQ = mk(0x1F170, 0x1F170)
PAREN = mk(0x249C, 0x249C)
SMALLCAPS = ci(dict(zip(L, "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ")))
UPSIDE = ci(dict(zip(L, "ɐqɔpǝɟƃɥᴉɾʞlɯuodbɹsʇnʌʍxʎz")))
SUPER = ci(dict(zip(L, "ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖqʳˢᵗᵘᵛʷˣʸᶻ")))
CUTE = ci(dict(zip(L, "卂乃匚刀乇下厶卄工丁长乚从𠘨口尸㔿尺丂ㄒㄩᐯ山乂ㄚ乙")))
THAI = ci(dict(zip(L, ["ค", "๒", "ς", "๔", "є", "Ŧ", "ﻮ", "ђ", "เ", "ן", "к", "ɭ", "๓", "ภ", "๏",
                       "ק", "ợ", "г", "ร", "Շ", "ย", "ש", "ฬ", "א", "ץ", "չ"])))

def mix_of(lo, up, dg):
    """خط مخلوط: حروف صغيرة بخط، كبيرة بخط تاني، وأرقام بخط تالت."""
    def f(t):
        out = []
        for c in t:
            if c in string.ascii_lowercase: out.append(lo.get(c, c))
            elif c in string.ascii_uppercase: out.append(up.get(c, c))
            elif c in string.digits: out.append(dg.get(c, c))
            else: out.append(c)
        return "".join(out)
    return f

MIXES = [
    mix_of(BOLD, SANS, SANS),          # 𝐚𝐫𝐭𝐢𝐬𝐭 + 𝖬𝖪 + 𝟥
    mix_of(BSCRIPT, BOLD, SANSB),
    mix_of(SMALLCAPS, BFRAK, DOUBLE),
    mix_of(SANSB, BSCRIPT, MONO),
    mix_of(ITAL, SANSB, BOLD),
    mix_of(MONO, BOLD, SANS),
    mix_of(SMALLCAPS, SANSB, SANSB),
    mix_of(BI, DOUBLE, SANSBI),
]

WRAPS = [
    "꧁{}꧂", "★彡{}彡★", "『{}』", "【{}】", "•°¯`•• {} ••´¯°•", "✦ {} ✦", "ღ {} ღ", "♛ {} ♛",
    "༺ {} ༻", "▄︻デ{}══━一", "⌁ {} ⌁", "{} ツ", "•{}•", "⟦{}⟧", "☆ {} ☆", "❝ {} ❞", "✿ {} ✿",
    "⚡ {} ⚡", "♡ {} ♡", "ᴅᴇᴠ ✦ {}", "{} ☠", "🔥 {} 🔥", "▓▒░ {} ░▒▓", "-`ღ´- {} -`ღ´-",
    "⫷ {} ⫸", "◥꧁ {} ꧂◤", "𓆩 {} 𓆪", "┋{}┋", "❖ {} ❖", "⋆｡°✩ {} ✩°｡⋆", "ꜱᴛᴀʀ ★ {}",
    "↝ {} ↜", "♪ {} ♪", "⛧ {} ⛧",
]

def dedupe(lst):
    seen, out = set(), []
    for s in lst:
        if s and s not in seen:
            seen.add(s); out.append(s)
    return out

def english_fonts(t):
    """قسم الخطوط: تحويل الحروف لخطوط يونيكود مختلفة (إنجليزي بس)."""
    maps = [BOLD, ITAL, BI, SCRIPT, BSCRIPT, FRAK, BFRAK, DOUBLE, SANS, SANSB, SANSI, SANSBI,
            MONO, SMALLCAPS, CIRC, NEGCIRC, SQ, NSQ, PAREN, FULL, SUPER, CUTE, THAI]
    s = [conv(t, m) for m in maps]
    s.append(conv(t, UPSIDE)[::-1])
    s += [m(t) for m in MIXES]
    s.append(" ".join(conv(t, BOLD)))
    s.append(" ".join(conv(t, SANSB)))
    for ch in ("\u0336", "\u0332", "\u0333", "\u0305", "\u0338", "\u0334", "\u035E", "\u0489",
               "\u0323", "\u033F", "\u0347"):
        s.append(comb(t, ch))
    return dedupe(s)

def english_decor(t):
    """قسم الزخرفة (إنجليزي): إطارات ورموز حوالين الاسم."""
    bases = [{}, BOLD, BSCRIPT, SMALLCAPS, BFRAK, SANSB, DOUBLE, ITAL, MONO]
    s = []
    for i, w in enumerate(WRAPS):
        s.append(w.format(t))
        s.append(w.format(conv(t, bases[i % len(bases)])))
    return dedupe(s)

AR_RE = re.compile(r"[\u0600-\u06FF]")
NOJOIN = set("ادذرزوأإآؤةىءٱ")

def isl(c):
    return "\u0621" <= c <= "\u064A" and c != "\u0640"

def tatweel(t, n=1):
    out, i = [], 0
    while i < len(t):
        c = t[i]; out.append(c); i += 1
        while i < len(t) and "\u064B" <= t[i] <= "\u0652":
            out.append(t[i]); i += 1
        if isl(c) and c not in NOJOIN and i < len(t) and isl(t[i]):
            out.append("ـ" * n)
    return "".join(out)

def harakat(t, cycle):
    out, k = [], 0
    for c in t:
        out.append(c)
        if isl(c) and c not in "اىء":
            out.append(cycle[k % len(cycle)]); k += 1
    return "".join(out)

def arabic_styles(t):
    t = re.sub(r"[\u064B-\u0652\u0640]", "", t)  # شيل التشكيل القديم
    tw = tatweel(t, 1)
    fancy = tatweel(harakat(t, ["َ", "ُ", "ِ"]), 1)
    persian = t.translate(str.maketrans({"ك": "ک", "ي": "ی", "ة": "ۃ", "ه": "ھ", "ى": "ی"}))
    letters = [c for c in t if not c.isspace()]
    s = [
        tw, tatweel(t, 2), tatweel(t, 3), fancy,
        harakat(t, ["َ", "ُ", "ِ"]), harakat(t, ["ْ"]), harakat(t, ["َّ"]), harakat(t, ["ٍ", "ٌ", "ً"]),
        tatweel(harakat(t, ["َّ"]), 1), persian, tatweel(persian, 1),
        ".".join(letters), " ".join(letters), "•".join(letters), "ـ".join(letters),
    ]
    ar_wraps = ["﴿{}﴾", "꧁{}꧂", "★彡{}彡★", "『{}』", "【{}】", "✿ {} ✿", "ღ {} ღ", "♛ {} ♛", "༺ {} ༻",
                "⚜ {} ⚜", "•°•{}•°•", "✦ {} ✦", "❝ {} ❞", "☆ {} ☆", "⸙ {} ⸙", "┊{}┊", "❀ {} ❀",
                "🌹 {} 🌹", "👑 {} 👑", "{} ツ", "~ {} ~", "❥ {} ❥"]
    for i, w in enumerate(ar_wraps):
        s.append(w.format(fancy if i % 2 else tw))
    return dedupe(s)

async def send_styles(msg, styles, title):
    lines = [f"<code>{html.escape(x)}</code>" for x in styles]
    chunks, cur, size = [], [], 0
    for ln in lines:
        if size + len(ln) > 3400 and cur:
            chunks.append(cur); cur, size = [], 0
        cur.append(ln); size += len(ln) + 2
    if cur:
        chunks.append(cur)
    await msg.reply_text(f"{title}\n<b>اضغط على أي واحدة عشان تنسخها</b> 👇", parse_mode=ParseMode.HTML)
    for i, c in enumerate(chunks):
        kb = None
        if i == len(chunks) - 1:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔁 رجوع لقائمة الزخرفة والخطوط", callback_data="deco_menu")]])
        await msg.reply_text("\n\n".join(c), parse_mode=ParseMode.HTML, reply_markup=kb)

async def deco_menu(msg):
    kb = [[InlineKeyboardButton("🎀 زخرفة", callback_data="deco_pick"),
           InlineKeyboardButton("🔠 خطوط", callback_data="font_en")]]
    await msg.reply_text(
        "✨ قسم الزخرفة والخطوط\n\n"
        "🎀 زخرفة ← عربي وإنجليزي (إطارات ورموز وتطويل)\n"
        "🔠 خطوط ← إنجليزي بس (العربي ملوش خطوط)\n\n"
        "اختار القسم 👇", reply_markup=InlineKeyboardMarkup(kb))

async def deco_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id in banned_users:
        return
    d = q.data
    if d == "deco_menu":
        context.user_data.clear()
        await deco_menu(q.message)
    elif d == "deco_pick":
        kb = [[InlineKeyboardButton("🔤 زخرفة عربي", callback_data="deco_ar"),
               InlineKeyboardButton("🔡 زخرفة إنجليزي", callback_data="deco_en")]]
        await q.message.reply_text("🎀 اختار لغة الزخرفة 👇", reply_markup=InlineKeyboardMarkup(kb))
    elif d == "deco_ar":
        context.user_data["waiting_for"] = "deco_ar"
        await q.message.reply_text("✏️ ابعت الاسم العربي اللي عايز تزخرفه")
    elif d == "deco_en":
        context.user_data["waiting_for"] = "deco_en"
        await q.message.reply_text("✏️ ابعت الاسم الإنجليزي اللي عايز تزخرفه")
    elif d == "font_en":
        context.user_data["waiting_for"] = "font_en"
        await q.message.reply_text("✏️ ابعت النص الإنجليزي اللي عايز تحوله لخطوط")

# ───────────────────────── الأوامر الأساسية ─────────────────────────
async def guard(update, context):
    """True لو المستخدم مسموحله يكمل."""
    uid = update.effective_user.id
    msg = update.effective_message
    if uid in banned_users:
        await msg.reply_text("⛔️ أنت محظور من استخدام البوت!")
        return False
    if not bot_active and not is_admin(uid):
        await msg.reply_text("⚠️ البوت متوقف حالياً للصيانة\nارجع بعدين يسطا 🔧")
        return False
    if not await check_subscription(context.bot, uid):
        await force_subscribe_msg(msg)
        return False
    return True

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await register(update, context)
    if not await guard(update, context):
        return
    context.user_data.clear()
    await update.message.reply_text(welcome_text(), reply_markup=main_keyboard(user.id))

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 طريقة الاستخدام:\n\n"
        "• ابعت لينك يوتيوب ← اختار فيديو أو صوت ← اختار الجودة/الصيغة\n"
        "• اكتب أي كلمة ← هدورلك في يوتيوب تلقائي\n"
        "• ✨ الزخرفة والخطوط ← زخرفة (عربي/إنجليزي) وخطوط إنجليزي\n\n"
        "الأوامر: /start /search /deco /id /cancel\n"
        "ℹ️ حد تليجرام للبوتات 50MB، فالجودات الأكبر منه مش بتظهر.")

async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"🆔 ID بتاعك: <code>{update.effective_user.id}</code>", parse_mode=ParseMode.HTML)

async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("✅ تم الإلغاء")

async def deco_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await guard(update, context):
        await deco_menu(update.message)

async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await guard(update, context):
        return
    context.user_data["waiting_for"] = "search_query"
    await update.message.reply_text("🔍 ابعت كلمة البحث اللي عايز تدور عليها")

# ───────────────────────── لوحة التحكم ─────────────────────────
def panel_keyboard(user_id):
    b = [
        [InlineKeyboardButton("👥 عدد المستخدمين", callback_data="panel_users_count"),
         InlineKeyboardButton("🚫 المحظورين", callback_data="panel_banned_list")],
        [InlineKeyboardButton("⛔️ حظر مستخدم", callback_data="panel_ban_user"),
         InlineKeyboardButton("✅ فك الحظر", callback_data="panel_unban_user")],
        [InlineKeyboardButton("🛡 عدد المشرفين", callback_data="panel_admins_list")],
    ]
    if is_owner(user_id):
        b += [
            [InlineKeyboardButton("➕ إضافة مشرف", callback_data="panel_add_admin"),
             InlineKeyboardButton("➖ عزل مشرف", callback_data="panel_remove_admin")],
            [InlineKeyboardButton("📢 إضافة قناة شرط", callback_data="panel_add_channel"),
             InlineKeyboardButton("🗑 إزالة قناة", callback_data="panel_remove_channel")],
            [InlineKeyboardButton("✏️ تعديل رسالة الترحيب", callback_data="panel_edit_welcome"),
             InlineKeyboardButton("📣 نشر رسالة", callback_data="panel_broadcast")],
            [InlineKeyboardButton("🔖 تغيير يوزر المالك", callback_data="panel_edit_owner_user")],
            [InlineKeyboardButton("🔴 إيقاف البوت", callback_data="panel_stop_bot") if bot_active
             else InlineKeyboardButton("🟢 تشغيل البوت", callback_data="panel_start_bot")],
        ]
    return InlineKeyboardMarkup(b)

async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_admin(user.id):
        await update.message.reply_text("⛔️ هذا الأمر للمشرفين فقط!")
        return
    role = "👑 المالك" if is_owner(user.id) else "🛡 مشرف"
    await update.message.reply_text(f"🎛 لوحة التحكم\n\n{role}: {user.first_name}",
                                    reply_markup=panel_keyboard(user.id))

async def user_line(bot, uid):
    try:
        u = await bot.get_chat(uid)
        un = f"@{u.username}" if u.username else "لا يوجد"
        return f"👤 {html.escape(u.full_name)}\n🔖 {html.escape(un)}\n🆔 <code>{uid}</code>\n\n"
    except Exception:
        return f"🆔 <code>{uid}</code>\n\n"

OWNER_ONLY = {"panel_add_admin", "panel_remove_admin", "panel_add_channel", "panel_remove_channel",
              "panel_edit_welcome", "panel_broadcast", "panel_stop_bot", "panel_start_bot",
              "panel_edit_owner_user"}

async def panel_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global bot_active
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    d = q.data
    if not is_admin(uid):
        await q.message.reply_text("⛔️ غير مصرح لك!")
        return
    if d in OWNER_ONLY and not is_owner(uid):
        await q.message.reply_text("⛔️ هذا الأمر للمالك فقط!")
        return
    reply = q.message.reply_text
    if d == "panel_users_count":
        await reply(f"📊 إحصائيات البوت\n\n👥 المستخدمين: {len(known_users)}\n🛡 المشرفين: {len(ADMINS)}\n"
                    f"🚫 المحظورين: {len(banned_users)}\n📥 التحميلات: {stats['downloads']}\n"
                    f"📢 قنوات الاشتراك: {len(FORCE_CHANNELS)}")
    elif d == "panel_banned_list":
        if not banned_users:
            await reply("✅ لا يوجد مستخدمين محظورين")
        else:
            text = "🚫 قائمة المحظورين:\n\n"
            for b in banned_users:
                text += await user_line(context.bot, b)
            await reply(text, parse_mode=ParseMode.HTML)
    elif d == "panel_ban_user":
        context.user_data["waiting_for"] = "ban_user"
        await reply("✏️ ابعت اليوزر أو الـ ID للمستخدم اللي عايز تحظره\n\nمثال: @username أو 123456789")
    elif d == "panel_unban_user":
        context.user_data["waiting_for"] = "unban_user"
        await reply("✏️ ابعت اليوزر أو الـ ID للمستخدم اللي عايز تفك حظره")
    elif d == "panel_admins_list":
        text = f"🛡 قائمة المشرفين ({len(ADMINS)}):\n\n"
        for a in ADMINS:
            text += await user_line(context.bot, a)
        text += "👑 المالك:\n" + await user_line(context.bot, OWNER_ID)
        await reply(text, parse_mode=ParseMode.HTML)
    elif d == "panel_add_admin":
        context.user_data["waiting_for"] = "add_admin"
        await reply("✏️ ابعت اليوزر أو الـ ID للشخص اللي عايز تضيفه مشرف")
    elif d == "panel_remove_admin":
        context.user_data["waiting_for"] = "remove_admin"
        await reply("✏️ ابعت اليوزر أو الـ ID للمشرف اللي عايز تعزله")
    elif d == "panel_add_channel":
        context.user_data["waiting_for"] = "add_channel"
        await reply("✏️ ابعت يوزر القناة (مثال: @ChannelName)\n\n⚠️ لازم البوت يكون أدمن في القناة")
    elif d == "panel_remove_channel":
        if not FORCE_CHANNELS:
            await reply("⚠️ لا توجد قنوات لإزالتها")
            return
        kb = [[InlineKeyboardButton(f"🗑 {ch}", callback_data=f"remove_ch_{ch}")] for ch in FORCE_CHANNELS]
        await reply("اختر القناة اللي عايز تشيلها:", reply_markup=InlineKeyboardMarkup(kb))
    elif d == "panel_edit_welcome":
        context.user_data["waiting_for"] = "edit_welcome"
        await reply("✏️ ابعت رسالة الترحيب الجديدة\n\n"
                    "💡 اكتب {CREATER_USERNAME} في أي مكان وهيتبدل بيوزر المالك الحالي تلقائي "
                    "(وبيتحدث لوحده لما تغير اليوزر)\n\n"
                    f"الرسالة الحالية:\n{WELCOME_MSG['text']}")
    elif d == "panel_edit_owner_user":
        context.user_data["waiting_for"] = "edit_owner_user"
        await reply(f"🔖 يوزر المالك الحالي: {owner_tag()}\n\n"
                    "✏️ ابعت اليوزر الجديد (مثال: @username)\n"
                    "هيتغير في رسالة الترحيب وفي كابشن الفيديوهات والصوتيات.")
    elif d == "panel_broadcast":
        context.user_data["waiting_for"] = "broadcast"
        await reply("✏️ ابعت الرسالة اللي عايز تنشرها لكل المستخدمين")
    elif d == "panel_stop_bot":
        bot_active = False
        await reply("🔴 تم إيقاف البوت للمستخدمين العاديين\n\n✅ المشرفين والمالك يقدروا يستخدموه عادي")
    elif d == "panel_start_bot":
        bot_active = True
        await reply("🟢 تم تشغيل البوت بنجاح!")

async def remove_channel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not is_owner(q.from_user.id):
        return
    ch = q.data.replace("remove_ch_", "", 1)
    if ch in FORCE_CHANNELS:
        FORCE_CHANNELS.remove(ch)
        save()
        await q.message.reply_text(f"✅ تم حذف القناة {ch} من قائمة الاشتراك الإجباري")

async def check_subscription_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if await check_subscription(context.bot, q.from_user.id):
        await q.answer()
        try:
            await q.message.delete()
        except Exception:
            pass
        await context.bot.send_message(q.from_user.id, welcome_text(),
                                       reply_markup=main_keyboard(q.from_user.id))
    else:
        await q.answer("⚠️ لسه مشتركتش في كل القنوات!", show_alert=True)

# ───────────────────────── البحث ─────────────────────────
def yt_search(query):
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(f"ytsearch10:{query}", download=False).get("entries") or []

async def do_search(update, context, query):
    wait = await update.message.reply_text("🔍 جاري البحث...")
    try:
        results = await asyncio.to_thread(yt_search, query)
    except Exception as e:
        print("search error:", e)
        await wait.edit_text("❌ حصل خطأ في البحث")
        return
    buttons, store = [], {}
    for i, v in enumerate([r for r in results if r and r.get("id")][:10]):
        store[f"vid_{i}"] = f"https://www.youtube.com/watch?v={v['id']}"
        dur = f" ({fmt_dur(v['duration'])})" if v.get("duration") else ""
        title = (v.get("title") or "بدون عنوان")[:45]
        buttons.append([InlineKeyboardButton(f"🎬 {title}{dur}", callback_data=f"vid_{i}")])
    if not buttons:
        await wait.edit_text("❌ مفيش نتائج!")
        return
    context.user_data["results"] = store
    await wait.edit_text("🔍 نتائج البحث:", reply_markup=InlineKeyboardMarkup(buttons))

async def search_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id in banned_users:
        return
    if not await check_subscription(context.bot, q.from_user.id):
        await q.message.reply_text("⚠️ لازم تشترك في القنوات الأول!")
        return
    url = (context.user_data.get("results") or {}).get(q.data)
    if not url:
        await q.message.reply_text("⌛️ النتايج دي قديمة، ابحث تاني")
        return
    await prepare_link(q.message, context, url)

# ───────────────────────── فحص الفيديو واختيار الجودة ─────────────────────────
def fetch_info(url):
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    dur = info.get("duration") or 0
    fmts = info.get("formats") or []

    def size(f):
        s = f.get("filesize") or f.get("filesize_approx")
        if not s and f.get("tbr") and dur:
            s = int(f["tbr"] * 1000 / 8 * dur)
        return int(s or 0)

    def pack(f):
        return {"url": f["url"], "headers": f.get("http_headers") or {}}

    audios = [f for f in fmts if f.get("url") and f.get("acodec") not in (None, "none")
              and f.get("vcodec") in (None, "none")]
    best_a = max(audios, key=lambda f: (f.get("ext") == "m4a", f.get("abr") or f.get("tbr") or 0), default=None)
    a_size = size(best_a) if best_a else 0

    vids = [f for f in fmts if f.get("url") and f.get("height") and f.get("vcodec") not in (None, "none")
            and f.get("ext") in ("mp4", "webm") and "m3u8" not in str(f.get("protocol", ""))]
    by_h = defaultdict(list)
    for f in vids:
        by_h[f["height"]].append(f)

    options, skipped = {}, []
    for h, lst in by_h.items():
        lst.sort(key=lambda f: (str(f.get("vcodec", "")).startswith("avc1"), f.get("tbr") or 0), reverse=True)
        too_big = False
        for f in lst:
            progressive = f.get("acodec") not in (None, "none")
            if not progressive and not best_a:
                continue
            total = size(f) + (0 if progressive else a_size)
            if total and total > MAX_BYTES:
                too_big = True
                continue
            options[h] = {"v": pack(f), "a": None if progressive else pack(best_a),
                          "size": total, "w": f.get("width"), "h": h}
            break
        if h not in options and too_big:
            skipped.append(h)

    return {
        "url": url, "title": info.get("title") or "video", "duration": dur,
        "uploader": info.get("uploader") or "",
        "options": dict(sorted(options.items(), reverse=True)),
        "skipped": sorted(skipped, reverse=True),
        "audio": {"src": pack(best_a), "size": a_size} if best_a and (not a_size or a_size <= MAX_BYTES) else None,
    }

async def prepare_link(msg, context, url):
    wait = await msg.reply_text("🔎 جاري فحص الفيديو...")
    try:
        info = await asyncio.to_thread(fetch_info, url)
    except Exception as e:
        print("info error:", e)
        await wait.edit_text("❌ معرفتش أقرا الفيديو ده. تأكد من اللينك أو جرب تاني.")
        return
    context.user_data["info"] = info
    kb = [[InlineKeyboardButton("🎬 فيديو", callback_data="format_video"),
           InlineKeyboardButton("🎧 صوت", callback_data="format_audio")]]
    await wait.edit_text(
        f"🎞 {info['title'][:120]}\n👤 {info['uploader']}\n⏱ {fmt_dur(info['duration'])}\n\n📦 اختر الصيغة:",
        reply_markup=InlineKeyboardMarkup(kb))

async def format_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id in banned_users:
        return
    if not await check_subscription(context.bot, q.from_user.id):
        await q.message.reply_text("⚠️ لازم تشترك في القنوات الأول!")
        return
    info = context.user_data.get("info")
    if not info:
        await q.message.reply_text("⌛️ الجلسة انتهت، ابعت اللينك تاني")
        return
    if q.data == "format_audio":
        if not info["audio"]:
            await q.message.reply_text("❌ الصوت ده مش متاح أو حجمه أكبر من حد تليجرام (50MB)")
            return
        kb = [[InlineKeyboardButton("🎵 MP3", callback_data="a_mp3"),
               InlineKeyboardButton("🎼 WAV", callback_data="a_wav")],
              [InlineKeyboardButton("🎙 ريكورد (فويس)", callback_data="a_voice")]]
        await q.message.edit_text(
            "🎧 اختر صيغة الصوت:\n\n"
            "🎵 MP3 ← الأشهر وحجمه صغير\n"
            "🎼 WAV ← جودة خام (حجمه كبير، للمقاطع القصيرة)\n"
            "🎙 ريكورد ← بيتبعت كرسالة صوتية في تليجرام",
            reply_markup=InlineKeyboardMarkup(kb))
        return
    # فيديو: اعرض الجودات المتاحة فعلاً (اللي بتناسب حد تليجرام 50MB)
    opts = info["options"]
    if not opts:
        await q.message.edit_text("⚠️ كل جودات الفيديو ده أكبر من حد تليجرام (50MB).\nجرب تحميل الصوت 🎧")
        return
    top = max(opts)
    kb = [[InlineKeyboardButton(f"⭐ أعلى جودة ({q_label(top)} • {fmt_size(opts[top]['size'])})",
                                callback_data="q_best")]]
    row = []
    for h, o in opts.items():
        row.append(InlineKeyboardButton(f"{q_label(h)} • {fmt_size(o['size'])}", callback_data=f"q_{h}"))
        if len(row) == 2:
            kb.append(row); row = []
    if row:
        kb.append(row)
    text = "🎚 اختر الجودة:"
    if info.get("skipped"):
        hidden = ", ".join(q_label(h) for h in info["skipped"])
        text += f"\n\nℹ️ جودات مخفية لأنها أكبر من حد تليجرام (50MB): {hidden}"
    await q.message.edit_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def quality_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id in banned_users:
        return
    if not await check_subscription(context.bot, q.from_user.id):
        await q.message.reply_text("⚠️ لازم تشترك في القنوات الأول!")
        return
    val = q.data[2:]
    await download_and_send(q, context, "video", "best" if val == "best" else int(val))

async def audio_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id in banned_users:
        return
    if not await check_subscription(context.bot, q.from_user.id):
        await q.message.reply_text("⚠️ لازم تشترك في القنوات الأول!")
        return
    await download_and_send(q, context, "audio", q.data[2:])   # mp3 / wav / voice

# ───────────────────────── التحميل في الذاكرة (من غير تخزين) ─────────────────────────
class TooBig(Exception):
    pass

def fix_wav_header(buf):
    """ffmpeg بيكتب ويف على pipe من غير أحجام صحيحة، فبنصلح الهيدر في الرام."""
    with buf.getbuffer() as b:
        total = len(b)
        i = bytes(b[:512]).find(b"data")
        if i > 0 and total > i + 8:
            b[4:8] = (total - 8).to_bytes(4, "little")
            b[i + 4:i + 8] = (total - i - 8).to_bytes(4, "little")

def ffmpeg_grab(sources, kind, limit):
    """بيسحب الميديا ويحولها/يدمجها ويطلعها على pipe -> RAM. مفيش ملفات على الجهاز.
    kind: video | mp3 | wav | voice"""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    for s in sources:
        hdr = "".join(f"{k}: {v}\r\n" for k, v in s["headers"].items())
        # لو النت فصل: يحاول يرجع، ولو ماردش 20 ثانية يقفل (مفيش تعليق للأبد)
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
                "-rw_timeout", "20000000", "-headers", hdr, "-i", s["url"]]
    if kind == "mp3":
        cmd += ["-vn", "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "192k",
                "-id3v2_version", "3", "-f", "mp3", "pipe:1"]
    elif kind == "wav":
        cmd += ["-vn", "-map", "0:a:0", "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2",
                "-fflags", "+bitexact", "-f", "wav", "pipe:1"]
    elif kind == "voice":
        cmd += ["-vn", "-map", "0:a:0", "-c:a", "libopus", "-b:a", "64k", "-ar", "48000",
                "-ac", "1", "-f", "ogg", "pipe:1"]
    else:
        if len(sources) == 2:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        cmd += ["-c", "copy", "-movflags", "frag_keyframe+empty_moov+default_base_moof",
                "-f", "mp4", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buf, total = io.BytesIO(), 0
    try:
        while True:
            chunk = proc.stdout.read(1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                proc.kill()
                raise TooBig()
            buf.write(chunk)
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    if proc.returncode != 0 or total == 0:
        buf.close()
        raise RuntimeError("ffmpeg failed")
    if kind == "wav":
        fix_wav_header(buf)
    buf.seek(0)
    return buf

async def download_and_send(q, context, mode, choice):
    uid = q.from_user.id
    info = context.user_data.get("info")
    if not info:
        await q.message.reply_text("⌛️ الجلسة انتهت، ابعت اللينك تاني")
        return

    o = None
    if mode == "audio":
        kind = choice                       # mp3 / wav / voice
        sources = [info["audio"]["src"]]
    else:
        kind = "video"
        height = max(info["options"]) if choice == "best" else choice
        o = info["options"].get(height)
        if not o:
            await q.message.reply_text("⌛️ الجودة دي مش متاحة، ابعت اللينك تاني")
            return
        sources = [o["v"]] + ([o["a"]] if o["a"] else [])

    if uid in busy_users:
        await q.message.reply_text("⏳ استنى التحميل الحالي يخلص الأول")
        return
    busy_users.add(uid)
    status = await q.message.reply_text("⏳ في الدور... هبدأ حالاً")
    buf = None
    try:
        async with download_sem:
            if is_admin(uid):
                await status.edit_text("⏬ جاري التحميل (في الذاكرة المؤقتة، مفيش حاجة بتتخزن على الموبايل)...")
            else:
                await status.edit_text("⏬ جاري التحميل...")
            buf = await asyncio.to_thread(ffmpeg_grab, sources, kind, MAX_BYTES)
            await status.edit_text("📤 جاري الرفع...")
            name = safe_name(info["title"])
            caption = f"🎞 {info['title'][:200]}\n🤖 {owner_tag()}"
            dur = int(info["duration"] or 0)
            net = dict(read_timeout=600, write_timeout=600, connect_timeout=60)
            if kind == "mp3":
                await q.message.reply_audio(
                    audio=InputFile(buf, filename=f"{name}.mp3"), title=info["title"][:60],
                    performer=info["uploader"][:60] or None, duration=dur, caption=caption, **net)
            elif kind == "wav":
                await q.message.reply_document(
                    document=InputFile(buf, filename=f"{name}.wav"), caption=caption, **net)
            elif kind == "voice":
                await q.message.reply_voice(
                    voice=InputFile(buf, filename=f"{name}.ogg"), duration=dur, caption=caption, **net)
            else:
                await q.message.reply_video(
                    video=InputFile(buf, filename=f"{name}.mp4"), duration=dur,
                    width=o.get("w"), height=o.get("h"), supports_streaming=True, caption=caption, **net)
        stats["downloads"] += 1
        save()
        try:
            await status.delete()
        except Exception:
            pass
    except TooBig:
        extra = " (جرب MP3 أو ريكورد لأنهم أصغر)" if kind == "wav" else ""
        await status.edit_text(f"❌ الملف طلع أكبر من حد تليجرام (50MB)، اختار جودة/صيغة أصغر.{extra}")
    except Exception as e:
        print("download error:", e)
        await status.edit_text("❌ حصل خطأ في التحميل. تأكد إن ffmpeg متثبت وجرب جودة أو صيغة تانية.")
    finally:
        busy_users.discard(uid)
        if buf:
            buf.close()

# ───────────────────────── معالج النصوص ─────────────────────────
async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    text = (update.message.text or "").strip()
    if not text:
        return

    # أزرار الكيبورد
    if text == "🚀 ابدأ التحميل":
        context.user_data.clear()
        if await guard(update, context):
            await update.message.reply_text("📎 ابعت لينك الفيديو من يوتيوب، أو اكتب اسمه وهدورلك عليه 🔎")
        return
    if text == "🔍 بحث":
        await search_cmd(update, context); return
    if text == "✨ الزخرفة والخطوط":
        context.user_data.clear()
        await deco_cmd(update, context); return
    if text == "🛠 لوحة التحكم":
        await panel(update, context); return

    if user.id in banned_users:
        return
    if not bot_active and not is_admin(user.id):
        return
    await register(update, context)
    if not is_admin(user.id):
        if contains_bad_words(text):
            try:
                await update.message.delete()
            except Exception:
                pass
            await update.message.reply_text("⛔️ ممنوع الكلام ده هنا!")
            return
        if not anti_spam(user.id):
            return
    if not await check_subscription(context.bot, user.id):
        await force_subscribe_msg(update.message)
        return

    w = context.user_data.get("waiting_for")

    # ─── عمليات الإدارة ───
    if w in ("ban_user", "unban_user", "add_admin", "remove_admin") and is_admin(user.id):
        owner_ops = ("add_admin", "remove_admin")
        if w in owner_ops and not is_owner(user.id):
            return
        try:
            tid = await resolve_id(context.bot, text)
        except Exception:
            await update.message.reply_text("❌ حصل خطأ! تأكد من الـ ID أو اليوزر")
            return
        if w == "ban_user":
            if is_owner(tid):
                await update.message.reply_text("❌ ما ينفعش تحظر المالك!"); return
            banned_users.add(tid); save(); context.user_data.clear()
            await update.message.reply_text(f"✅ تم حظر المستخدم <code>{tid}</code>", parse_mode=ParseMode.HTML)
        elif w == "unban_user":
            if tid in banned_users:
                banned_users.discard(tid); save(); context.user_data.clear()
                await update.message.reply_text(f"✅ تم فك حظر <code>{tid}</code>", parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text("⚠️ المستخدم ده مش محظور أصلاً")
        elif w == "add_admin":
            ADMINS.add(tid); save(); context.user_data.clear()
            await update.message.reply_text(f"✅ تم إضافة <code>{tid}</code> كمشرف", parse_mode=ParseMode.HTML)
        else:
            if tid in ADMINS:
                ADMINS.discard(tid); save(); context.user_data.clear()
                await update.message.reply_text(f"✅ تم عزل المشرف <code>{tid}</code>", parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text("⚠️ هذا الشخص ليس مشرفاً")
        return

    if w == "add_channel" and is_owner(user.id):
        if not text.startswith("@"):
            await update.message.reply_text("❌ اليوزر لازم يبدأ بـ @"); return
        if text in FORCE_CHANNELS:
            await update.message.reply_text("⚠️ القناة دي موجودة فعلاً"); return
        try:
            await context.bot.get_chat_member(text, context.bot.id)
        except Exception:
            await update.message.reply_text("❌ معرفتش أوصل للقناة. تأكد من اليوزر وإن البوت أدمن فيها.")
            return
        FORCE_CHANNELS.append(text); save(); context.user_data.clear()
        await update.message.reply_text(f"✅ تم إضافة القناة {text} للاشتراك الإجباري")
        return

    if w == "edit_owner_user" and is_owner(user.id):
        name = text if text.startswith("@") else "@" + text
        if not re.fullmatch(r"@[A-Za-z0-9_]{4,32}", name):
            await update.message.reply_text("❌ اليوزر غلط. حروف إنجليزي وأرقام و _ بس (من 4 لـ 32 حرف)")
            return
        OWNER_USER["name"] = name
        save(); context.user_data.clear()
        await update.message.reply_text(f"✅ تم تغيير يوزر المالك إلى {name}")
        return

    if w == "edit_welcome" and is_owner(user.id):
        WELCOME_MSG["text"] = text      # بنحفظه زي ما هو، والـ {CREATER_USERNAME} بيتبدل وقت الإرسال
        save(); context.user_data.clear()
        await update.message.reply_text("✅ تم تحديث رسالة الترحيب!\n\nالرسالة الجديدة:\n" + welcome_text())
        return

    if w == "broadcast" and is_owner(user.id):
        context.user_data.clear()
        ok = bad = 0
        status = await update.message.reply_text("📤 جاري إرسال الرسالة...")
        for uid in list(known_users):
            try:
                await context.bot.send_message(uid, f"📢 رسالة من المطور:\n\n{text}")
                ok += 1
            except Exception:
                bad += 1
            await asyncio.sleep(0.05)
        await status.edit_text(f"✅ تم إرسال الرسالة\n\n✔️ نجح: {ok}\n❌ فشل: {bad}")
        return

    # ─── الزخرفة والخطوط ───
    if w in ("deco_ar", "deco_en", "font_en"):
        if len(text) > 40:
            await update.message.reply_text("⚠️ النص طويل، خليه أقل من 40 حرف")
            return
        if w == "font_en":
            if AR_RE.search(text):
                await update.message.reply_text("⚠️ الخطوط للإنجليزي بس. للعربي استخدم قسم الزخرفة 🎀\n"
                                                "ابعت نص إنجليزي تاني، أو /cancel للإلغاء")
                return
            context.user_data.clear()
            await send_styles(update.message, english_fonts(text), "🔠 <b>الخطوط</b>")
            return
        context.user_data.clear()
        styles = arabic_styles(text) if AR_RE.search(text) else english_decor(text)
        await send_styles(update.message, styles, "🎀 <b>الزخرفة</b>")
        return

    # ─── بحث بالزر ───
    if w == "search_query":
        context.user_data.clear()
        await do_search(update, context, text)
        return

    # ─── لينك يوتيوب ───
    if is_youtube_link(text):
        context.user_data.clear()
        await prepare_link(update.message, context, text)
        return

    # ─── بحث تلقائي: أي نص تاني = بحث في يوتيوب ───
    if len(text) >= 2 and not text.startswith("/"):
        await do_search(update, context, text)

# ───────────────────────── التشغيل ─────────────────────────
async def on_error(update, context):
    print("⚠️ خطأ:", context.error)

async def post_init(app):
    global download_sem
    download_sem = asyncio.Semaphore(MAX_PARALLEL_DOWNLOADS)

def main():
    app = (ApplicationBuilder().token(BOT_TOKEN).post_init(post_init)
           .concurrent_updates(True).build())
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("deco", deco_cmd))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CallbackQueryHandler(check_subscription_callback, pattern=r"^check_sub$"))
    app.add_handler(CallbackQueryHandler(panel_callbacks, pattern=r"^panel_"))
    app.add_handler(CallbackQueryHandler(remove_channel_callback, pattern=r"^remove_ch_"))
    app.add_handler(CallbackQueryHandler(deco_callback, pattern=r"^(deco_|font_)"))
    app.add_handler(CallbackQueryHandler(search_select, pattern=r"^vid_\d+$"))
    app.add_handler(CallbackQueryHandler(format_choice, pattern=r"^format_"))
    app.add_handler(CallbackQueryHandler(quality_choice, pattern=r"^q_(\d+|best)$"))
    app.add_handler(CallbackQueryHandler(audio_choice, pattern=r"^a_(mp3|wav|voice)$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(on_error)
    print("✅ البوت شغال...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
